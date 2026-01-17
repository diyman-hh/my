import requests
import time
import base64
import json

BASE_URL = "http://localhost:8100"  # Default WDA URL

def test_endpoint(name, method, url, data=None):
    print(f"Testing {name}...", end=" ")
    try:
        if method == "GET":
            response = requests.get(f"{BASE_URL}{url}")
        else:
            response = requests.post(f"{BASE_URL}{url}", json=data)
        
        if response.status_code == 200:
            print("✅ OK")
            return response.json()
        else:
            print(f"❌ Failed ({response.status_code})")
            print(response.text)
            return None
    except Exception as e:
        print(f"❌ Error: {e}")
        return None

def main():
    print(f"Starting ECWDA Feature Verification on {BASE_URL}")
    print("Ensure WDA is running on the simulator/device.")
    
    # Wait for WDA to be ready
    for i in range(5):
        try:
            requests.get(f"{BASE_URL}/status", timeout=2)
            print("WDA is reachable!")
            break
        except:
            print("Waiting for WDA...")
            time.sleep(2)
    else:
        print("❌ Could not connect to WDA. Exiting.")
        return

    # 1. Get Info
    info = test_endpoint("Get Info", "GET", "/wda/info")
    if info:
        print(f"   Features: {info.get('value', {}).get('features')}")

    # 2. Clipboard
    test_endpoint("Set Clipboard", "POST", "/wda/clipboard/set", {"text": "Hello ECWDA"})
    clip = test_endpoint("Get Clipboard", "GET", "/wda/clipboard/get")
    if clip and clip.get('value', {}).get('content') == "Hello ECWDA":
        print("   ✅ Clipboard content verified")
    else:
        print("   ❌ Clipboard verification failed")

    # 3. Base64
    original = "Hello World"
    encoded = test_endpoint("Base64 Encode", "POST", "/wda/utils/base64/encode", {"text": original})
    if encoded:
        enc_str = encoded.get('value', {}).get('encoded')
        decoded = test_endpoint("Base64 Decode", "POST", "/wda/utils/base64/decode", {"encoded": enc_str})
        if decoded and decoded.get('value', {}).get('text') == original:
             print("   ✅ Base64 roundtrip verified")
    
    # 4. App Info
    test_endpoint("App Info", "GET", "/wda/app/info")

    # 5. Node operations (basic check)
    # Just check if we can call it, finding something might depend on the current app
    test_endpoint("Get All Nodes", "GET", "/wda/node/all")
    
    # 6. Utils
    test_endpoint("Vibrate", "POST", "/wda/utils/vibrate")

    print("\nVerification Complete.")

if __name__ == "__main__":
    main()
