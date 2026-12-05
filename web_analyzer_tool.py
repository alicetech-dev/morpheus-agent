import os
import json
import asyncio
import re
from datetime import datetime
from dotenv import load_dotenv
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from improved_image_downloader import download_large_images
from image_analizer import analyze_images_in_directory

# --- CONFIGURATION ---
load_dotenv()
TARGET_URL = "https://www.emol.com"  # Replace with the target URL
OBSIDIAN_VAULT_PATH = os.getenv("OBSIDIAN_VAULT_PATH", "examples/obsidian_notes/")  # Path to your Obsidian vault

def create_obsidian_text_note(url, clean_text, vault_path):
    """Creates an Obsidian note with the clean text from the URL."""
    if not clean_text:
        print("[!] No clean text was extracted. Skipping text note creation.")
        return

    # Create a url slug for the filename
    url_slug = re.sub(r'https?://', '', url).replace('/', '_').replace('.', '_')
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    note_filename = f"Text_{url_slug}_{timestamp}.md"
    note_filepath = os.path.join(vault_path, note_filename)

    # Create vault directory if it doesn't exist
    if not os.path.exists(vault_path):
        os.makedirs(vault_path)

    content = f"# Web Content from: {url}\n\n"
    content += f"**Source:** <{url}>\n"
    content += f"**Scraped on:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
    content += "---\n\n"
    content += clean_text

    with open(note_filepath, 'w', encoding='utf-8') as f:
        f.write(content)
    
    print(f"[✔] Successfully created text note: {note_filepath}")

def create_obsidian_image_note(url, image_dir, descriptions_file, vault_path):
    """Creates an Obsidian note with the images and their descriptions."""
    if not descriptions_file or not os.path.exists(descriptions_file):
        print("[!] No descriptions file found. Skipping image note creation.")
        return

    with open(descriptions_file, 'r', encoding='utf-8') as f:
        descriptions = json.load(f)

    if not descriptions:
        print("[!] The descriptions file is empty. Skipping image note creation.")
        return

    url_slug = re.sub(r'https?://', '', url).replace('/', '_').replace('.', '_')
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    note_filename = f"Images_{url_slug}_{timestamp}.md"
    note_filepath = os.path.join(vault_path, note_filename)

    # Create vault directory if it doesn't exist
    if not os.path.exists(vault_path):
        os.makedirs(vault_path)

    content = f"# Image Analysis from: {url}\n\n"
    content += f"**Source:** <{url}>\n"
    content += f"**Analyzed on:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
    content += "---\n\n"

    for image_filename, description in descriptions.items():
        # We need the relative path from the vault for Obsidian links
        image_path_in_vault = os.path.join(image_dir, image_filename)
        content += f"## {image_filename}\n\n"
        content += f"![[{image_path_in_vault}]]\n\n"
        content += f"**Description:**\n{description}\n\n"
        content += "---\n\n"

    with open(note_filepath, 'w', encoding='utf-8') as f:
        f.write(content)

    print(f"[✔] Successfully created image note: {note_filepath}")

async def try_crawl_with_fallback(url):
    """Tries multiple strategies to crawl a URL, falling back if one fails."""
    
    # For crawl4ai 0.4.24, use simpler configuration
    strategies = [
        {
            "name": "Standard Chrome",
            "browser_config": BrowserConfig(
                headless=True,
                browser_type="chromium"
            )
        },
        {
            "name": "Firefox",
            "browser_config": BrowserConfig(
                headless=True,
                browser_type="firefox"
            )
        },
        {
            "name": "Non-headless Chrome",
            "browser_config": BrowserConfig(
                headless=False,
                browser_type="chromium"
            )
        }
    ]
    
    # Simplified crawler config for older version
    crawler_config = CrawlerRunConfig(
        word_count_threshold=10,
        remove_overlay_elements=True,
        bypass_cache=False
    )
    
    for strategy in strategies:
        print(f"[🔄] Trying crawling strategy: {strategy['name']}")
        
        async with AsyncWebCrawler(config=strategy["browser_config"]) as crawler:
            try:
                result = await crawler.arun(url=url, config=crawler_config)
                if result and result.markdown and len(result.markdown.strip()) > 100:
                    print(f"[✔] Success with {strategy['name']} strategy!")
                    return result.markdown
                else:
                    print(f"[⚠] {strategy['name']} returned empty or minimal content")
            except Exception as e:
                print(f"[❌] {strategy['name']} failed: {str(e)[:100]}...")
                continue
    
    print("[❌] All crawling strategies failed")
    return None

async def main_workflow(url):
    """Orchestrates the entire analysis workflow and returns the combined results."""
    print(f"--- Starting Full Web Analysis for: {url} ---")
    
    final_text_content = ""
    final_image_descriptions = {}

    # --- 1. Crawl for Text Content ---
    print("\n[1/3] Crawling website for text content...")
    clean_text = await try_crawl_with_fallback(url)
    
    if clean_text:
        print("[✔] Text content extracted successfully.")
        final_text_content = clean_text
        create_obsidian_text_note(url, clean_text, OBSIDIAN_VAULT_PATH)
    else:
        print("[❌] Failed to extract text content with all strategies.")

    # --- 2. Download Images ---
    print("\n[2/3] Downloading large images...")
    image_directory = download_large_images(url)

    # --- 3. Analyze Images ---
    if image_directory and os.listdir(image_directory):
        print("\n[3/3] Analyzing downloaded images...")
        url_slug = re.sub(r'https?://', '', url).replace('/', '_').replace('.', '_')
        descriptions_file = analyze_images_in_directory(image_directory, url_slug)
        
        if descriptions_file and os.path.exists(descriptions_file):
            print("[✔] Image analysis complete.")
            with open(descriptions_file, 'r', encoding='utf-8') as f:
                final_image_descriptions = json.load(f)
            create_obsidian_image_note(url, image_directory, descriptions_file, OBSIDIAN_VAULT_PATH)
        else:
            print("[!] Image analysis failed or produced no descriptions.")
    else:
        print("\n[3/3] No images were downloaded or found, skipping analysis.")

    print("\n--- Workflow Finished ---")
    return final_text_content, final_image_descriptions

if __name__ == "__main__":
    if not TARGET_URL or "example.com" in TARGET_URL:
        print("Please change the `TARGET_URL` variable in the script to a valid website.")
    else:
        # Since crawl4ai is async, we run the main workflow in an event loop.
        asyncio.run(main_workflow(TARGET_URL))
