import os
import requests
from bs4 import BeautifulSoup
from PIL import Image
from io import BytesIO
from urllib.parse import urljoin, urlparse
import re
import time
import random
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

def clean_filename(url):
    """Creates a clean filename from a URL."""
    # Get the last part of the URL path
    parsed_url = urlparse(url)
    path = parsed_url.path
    filename = os.path.basename(path)
    
    # If the filename is empty (e.g., for a root URL), use the domain
    if not filename:
        filename = parsed_url.netloc
        
    # Remove invalid characters
    filename = re.sub(r'[^a-zA-Z0-9._-]', '_', filename)
    
    # Truncate to a reasonable length
    return filename[:100]

def create_robust_session():
    """Creates a requests session with robust retry strategy and realistic headers."""
    session = requests.Session()
    
    # Configure retry strategy
    retry_strategy = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[403, 429, 500, 502, 503, 504],
    )
    
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    
    # Set realistic headers that mimic a real browser
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        'Accept-Language': 'en-US,en;q=0.9,es;q=0.8',
        'Accept-Encoding': 'gzip, deflate, br',
        'DNT': '1',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
        'Cache-Control': 'max-age=0',
    })
    
    return session

def download_large_images(url, output_dir="images", min_size=(300, 300)):
    """
    Downloads all images from a given URL that are larger than a minimum size.
    Includes anti-403 protection strategies.

    Args:
        url (str): The URL of the website to scrape.
        output_dir (str): The directory to save the images in.
        min_size (tuple): A tuple (width, height) for the minimum image size.

    Returns:
        str: The path to the directory where images were saved, or None if an error occurred.
    """
    print(f"[*] Starting image download from: {url}")
    
    # Create a unique directory for this URL
    url_slug = re.sub(r'https?://', '', url).replace('/', '_').replace('.', '_')
    url_specific_dir = os.path.join(output_dir, url_slug)
    
    if not os.path.exists(url_specific_dir):
        os.makedirs(url_specific_dir)
        print(f"[*] Created directory: {url_specific_dir}")

    # Create robust session
    session = create_robust_session()

    # Multiple strategies to try if one fails
    strategies = [
        {"name": "Standard", "additional_headers": {}},
        {"name": "Chrome Mobile", "additional_headers": {
            'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1'
        }},
        {"name": "Firefox", "additional_headers": {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/120.0'
        }},
        {"name": "With Referer", "additional_headers": {
            'Referer': url
        }}
    ]

    html_content = None
    
    # Try different strategies to get the main page
    for strategy in strategies:
        print(f"[🔄] Trying page fetch strategy: {strategy['name']}")
        try:
            # Update session headers for this strategy
            session.headers.update(strategy['additional_headers'])
            
            # Add random delay to appear more human-like
            time.sleep(random.uniform(1, 3))
            
            response = session.get(url, timeout=30)
            response.raise_for_status()
            
            html_content = response.text
            print(f"[✔] Successfully fetched page with {strategy['name']} strategy")
            break
            
        except requests.exceptions.RequestException as e:
            print(f"[❌] {strategy['name']} strategy failed: {e}")
            continue
    
    if not html_content:
        print("[❌] Failed to fetch the webpage with all strategies")
        return None

    soup = BeautifulSoup(html_content, 'html.parser')
    img_tags = soup.find_all('img')

    print(f"[*] Found {len(img_tags)} image tags. Checking sizes...")
    downloaded_count = 0

    for i, img_tag in enumerate(img_tags):
        img_url = img_tag.get('src')
        if not img_url:
            continue

        # Handle relative URLs
        img_url = urljoin(url, img_url)
        
        print(f"[{i+1}/{len(img_tags)}] Processing: {img_url[:60]}...")

        # Try different strategies for each image
        image_downloaded = False
        for strategy in strategies:
            if image_downloaded:
                break
                
            try:
                # Update headers for image request
                img_headers = session.headers.copy()
                img_headers.update(strategy['additional_headers'])
                img_headers['Referer'] = url  # Always set referer for images
                
                # Add delay between requests
                time.sleep(random.uniform(0.5, 2))
                
                img_response = session.get(img_url, stream=True, timeout=20, headers=img_headers)
                img_response.raise_for_status()
                
                # Read image from memory
                img_data = BytesIO(img_response.content)
                
                with Image.open(img_data) as img:
                    width, height = img.size
                    if width >= min_size[0] and height >= min_size[1]:
                        print(f"  [+] Found large image ({width}x{height})")
                        
                        # Save the image
                        filename = clean_filename(img_url)
                        if not filename.lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif')):
                            filename += '.jpg'  # Default extension
                            
                        filepath = os.path.join(url_specific_dir, filename)
                        
                        if os.path.exists(filepath):
                            print(f"  [=] Image already exists, skipping: {filename}")
                            continue

                        with open(filepath, 'wb') as f:
                            f.write(img_response.content)
                        downloaded_count += 1
                        image_downloaded = True
                        print(f"  [✔] Downloaded: {filename}")
                    else:
                        print(f"  [⚠] Image too small ({width}x{height}), skipping")
                        break  # No need to try other strategies for small images

            except Exception as e:
                print(f"  [!] {strategy['name']} failed for this image: {str(e)[:50]}...")
                continue

        if not image_downloaded and img_url:
            print(f"  [❌] Failed to download image with all strategies")
            
    print(f"[*] Download process completed.")
    print(f"[*] Downloaded {downloaded_count} images to '{url_specific_dir}'.")
    return url_specific_dir if downloaded_count > 0 else None

if __name__ == '__main__':
    # Example usage:
    target_url = "https://www.nasa.gov/hubble/"  # Replace with a URL you want to test
    if not target_url:
        print("Please set the target_url variable to run the example.")
    else:
        download_large_images(target_url)
