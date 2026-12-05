# alicia_amira_utils.py
import sys
import traceback
import datetime

# --- UTILITY CLASSES & FUNCTIONS ---
class Colors:
    HEADER, MAGENTA, BLUE, CYAN, GREEN, YELLOW, RED, ENDC, BOLD = '\033[95m', '\033[95m', '\033[94m', '\033[96m', '\033[92m', '\033[93m', '\033[91m', '\033[0m', '\033[1m'

def _safe_print_to_console(text_to_print: str):
    """
    Safely attempts to print to stdout. If a BlockingIOError occurs,
    it redirects the output to a debug log file.
    """
    try:
        sys.stdout.write(text_to_print + "\n")
        sys.stdout.flush()
    except BlockingIOError:
        with open('debug.log', 'a', encoding='utf-8') as f:
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"[{timestamp}] [BLOCKED_CONSOLE_OUTPUT] {text_to_print}\n")
            f.write("".join(traceback.format_stack(limit=5)))
            f.write("\n")
    except Exception as e:
        with open('debug.log', 'a', encoding='utf-8') as f:
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"[{timestamp}] [PRINT_ERROR] Unexpected error while printing: {e}\n")
            f.write(f"    Original Text: {text_to_print}\n")
            f.write("".join(traceback.format_exc()))
            f.write("\n")


def print_colored(text, color=Colors.ENDC):
    """Prints colored text to console, using the safe wrapper."""
    _safe_print_to_console(f"{color}{text}{Colors.ENDC}")


def print_debug(tag, content):
    """
    Prints debug information to console (truncated) and logs full content to debug.log.
    Handles BlockingIOError for console output.
    """
    MAX_DEBUG_CONSOLE_LEN = 1500 
    full_content_str = f"[{tag}]\n{content}\n"

    console_content_str = full_content_str
    if len(full_content_str) > MAX_DEBUG_CONSOLE_LEN:
        console_content_str = full_content_str[:MAX_DEBUG_CONSOLE_LEN] + "\n... (truncated for console, see debug.log for full)\n"
    
    # <<< CHANGE: Changed color from YELLOW to CYAN for better readability >>>
    _safe_print_to_console(f"{Colors.CYAN}{console_content_str}{Colors.ENDC}")


def log_colored(text, color=Colors.ENDC):
    """Logs colored text to console, using the safe print wrapper."""
    print_colored(text, color)
