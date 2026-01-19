#!/usr/bin/env python3
import requests
import json
import time
import sys

# Default WDA Port
PORT = 8100

def print_header(msg):
    print("\n" + "="*50)
    print(f" {msg}")
    print("="*50)

def check_wda_status(ip):
    url = f"http://{ip}:{PORT}/status"
    print(f"Checking connection to {url}...")
    try:
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            print("✅ WDA is Online!")
            print(f"   Device: {data.get('value', {}).get('device')}")
            print(f"   OS: {data.get('value', {}).get('os', {}).get('version')}")
            return True
        else:
            print(f"⚠️ WDA responded with status {resp.status_code}")
            return False
    except requests.exceptions.ConnectionError:
        print("❌ Connection Failed. Please ensure:")
        print("   1. Check device IP is correct")
        print("   2. Device and Mac are on the same WiFi")
        print("   3. WDA app is RUNNING on foreground")
        return False
    except Exception as e:
        print(f"❌ Error: {e}")
        return False

def test_ocr(ip):
    print_header("Testing OCR Function")
    url = f"http://{ip}:{PORT}/wda/ocr"
    
    # Simple payload
    payload = {} 
    
    start_time = time.time()
    try:
        resp = requests.post(url, json=payload, timeout=15)
        duration = time.time() - start_time
        
        if resp.status_code == 200:
            data = resp.json()
            texts = data.get('value', {}).get('texts', [])
            print(f"✅ OCR Success! ({duration:.2f}s)")
            print(f"   Found {len(texts)} text blocks.")
            
            # Print first 5 results
            for i, item in enumerate(texts[:5]):
                print(f"   [{i}] '{item.get('text')}' at {item.get('x')},{item.get('y')}")
        else:
            print(f"❌ OCR Request Failed: {resp.status_code}")
            print(resp.text)
            
    except Exception as e:
        print(f"❌ OCR Request Error: {e}")

def test_ecwda_info(ip):
    print_header("Checking ECWDA Capabilities")
    url = f"http://{ip}:{PORT}/wda/ecwda/info"
    
    try:
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            info = resp.json().get('value', {})
            print(f"✅ ECWDA Version: {info.get('version')}")
            print(f"   Features: {', '.join(info.get('features', []))}")
        else:
            print("⚠️ Could not get ECWDA info (Is this a standard WDA?)")
    except:
        pass

def main():
    print("WebDriverAgent (ECWDA) Tester")
    
    if len(sys.argv) > 1:
        ip = sys.argv[1]
    else:
        ip = input("Enter iPhone IP Address (e.g. 192.168.1.100): ").strip()

    if not ip:
        print("IP required.")
        return

    if check_wda_status(ip):
        test_ecwda_info(ip)
        test_ocr(ip)
        
        print_header("Test Complete")
        print("If OCR worked, your NCNN/OpenCV integration is successful!")
    else:
        print("\nCould not connect to WDA.")

if __name__ == "__main__":
    main()
