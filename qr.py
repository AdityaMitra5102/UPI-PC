#!/usr/bin/env python3
"""
Multi-monitor QR code scanner - extract UPI payment parameters.

Usage:
    from qr_scanner_clean import scan_qr_codes
    params = scan_qr_codes()
    print(params)
"""

import sys
from urllib.parse import urlparse, parse_qs, unquote

try:
    import mss
    from PIL import Image
    import numpy as np
    from qreader import QReader
except ImportError as e:
    raise ImportError(f"Missing dependency: {e}. Install with: pip install mss pillow numpy qreader torch")


def screenshot_all_monitors():
    """Capture all connected monitors."""
    with mss.MSS() as sct:
        monitors = sct.monitors[1:]
        if not monitors:
            return None
        
        if len(monitors) == 1:
            screenshot = sct.grab(monitors[0])
            return Image.frombytes(
                'RGB', (screenshot.width, screenshot.height), screenshot.rgb
            )
        
        total_width = sum(m['width'] for m in monitors)
        max_height = max(m['height'] for m in monitors)
        combined = Image.new('RGB', (total_width, max_height))
        x_offset = 0
        
        for monitor in monitors:
            screenshot = sct.grab(monitor)
            img = Image.frombytes(
                'RGB', (screenshot.width, screenshot.height), screenshot.rgb
            )
            combined.paste(img, (x_offset, 0))
            x_offset += monitor['width']
        
        return combined


def get_monitor_regions(image_width, image_height):
    """Get crop regions for each monitor."""
    regions = []
    x_offset = 0
    
    with mss.MSS() as sct:
        monitors = sct.monitors[1:]
        for monitor in monitors:
            regions.append((x_offset, 0, x_offset + monitor['width'], image_height))
            x_offset += monitor['width']
    
    return regions


def detect_qr_codes(image):
    """Detect QR codes in image."""
    qreader = QReader()
    results = qreader.detect_and_decode(np.array(image))
    return [r for r in results if r]


def extract_upi_parameters(uri):
    """Extract parameter values from UPI URI."""
    parsed = urlparse(uri)
    
    if parsed.scheme != 'upi' or (parsed.path != 'pay' and parsed.netloc != 'pay'):
        return None
    
    params = parse_qs(parsed.query)
    
    values = []
    for value_list in params.values():
        for value in value_list:
            values.append(unquote(value))
    
    return values if values else None


def scan_qr_codes():
    """
    Scan all monitors for QR codes and extract UPI payment parameters.
    
    Returns:
        list: Parameter values from UPI URIs, or empty list if none found.
    """
    image = screenshot_all_monitors()
    if not image:
        return []
    
    all_codes = detect_qr_codes(image)
    
    if not all_codes:
        regions = get_monitor_regions(image.width, image.height)
        for x1, y1, x2, y2 in regions:
            monitor_img = image.crop((x1, y1, x2, y2))
            codes = detect_qr_codes(monitor_img)
            if codes:
                all_codes.extend(codes)
    
    all_parameters = []
    for code in all_codes:
        if isinstance(code, str) and code.startswith('upi://pay?'):
            params = extract_upi_parameters(code)
            if params:
                all_parameters.extend(params)
    
    return all_parameters


if __name__ == '__main__':
    result = scan_qr_codes()
    print(result)