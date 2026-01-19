#!/usr/bin/env python3
import os
import subprocess
import time
import random
import string
import plistlib
import sys

# Configuration
TEAM_ID = "HBQHWTT87F"  # Detected from project
PROJECT_DIR = "/Users/hh/Desktop/my"
XCODE_PROJECT = os.path.join(PROJECT_DIR, "WebDriverAgent.xcodeproj")
SCHEME_NAME = "WebDriverAgentRunner"
BUILD_DIR = os.path.join(PROJECT_DIR, "Build_IPA")
ARCHIVE_PATH = os.path.join(BUILD_DIR, "WDA.xcarchive")
IPA_EXPORT_PATH = os.path.join(BUILD_DIR, "Output")

# Generate a unique Bundle ID to avoid conflict
def generate_bundle_id():
    suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"com.facebook.WebDriverAgentRunner.{suffix}"

NEW_BUNDLE_ID = generate_bundle_id()

def run_cmd(cmd, cwd=PROJECT_DIR):
    print(f"Executing: {cmd}")
    try:
        subprocess.check_call(cmd, shell=True, cwd=cwd)
        return True
    except subprocess.CalledProcessError as e:
        print(f"Error: {e}")
        return False

def create_export_options():
    options = {
        "method": "development",
        "teamID": TEAM_ID,
        "compileBitcode": False,
        "thinning": "&lt;none&gt;"
    }
    plist_path = os.path.join(BUILD_DIR, "ExportOptions.plist")
    with open(plist_path, 'wb') as f:
        plistlib.dump(options, f)
    return plist_path

def main():
    print(f"=== Starting WDA IPA Build ===")
    print(f"Team ID: {TEAM_ID}")
    print(f"New Bundle ID: {NEW_BUNDLE_ID}")
    
    if not os.path.exists(BUILD_DIR):
        os.makedirs(BUILD_DIR)

    # 1. Update Bundle ID in project (using sed for simplicity/speed)
    print("--- 1. Updating Bundle ID ---")
    # This is a bit brute-force, replacing the default bundle id
    run_cmd(f"sed -i '' 's/com.facebook.WebDriverAgentRunner/{NEW_BUNDLE_ID}/g' {XCODE_PROJECT}/project.pbxproj")
    
    # 2. Update Development Team
    print("--- 2. Setting Development Team ---")
    # Ensure all targets use the team ID
    run_cmd(f"sed -i '' 's/DEVELOPMENT_TEAM = \"\";/DEVELOPMENT_TEAM = {TEAM_ID};/g' {XCODE_PROJECT}/project.pbxproj")

    # 3. Clean
    print("--- 3. Cleaning ---")
    run_cmd(f"xcodebuild clean -project WebDriverAgent.xcodeproj -scheme {SCHEME_NAME} -configuration Release")

    # 4. Archive
    print("--- 4. Archiving (This may take a while...) ---")
    archive_cmd = (
        f"xcodebuild archive "
        f"-project WebDriverAgent.xcodeproj "
        f"-scheme {SCHEME_NAME} "
        f"-configuration Release "
        f"-destination 'generic/platform=iOS' "
        f"-archivePath {ARCHIVE_PATH} "
        f"CODE_SIGN_STYLE=Automatic "
        f"DEVELOPMENT_TEAM={TEAM_ID} "
        f"PRODUCT_BUNDLE_IDENTIFIER={NEW_BUNDLE_ID}"
    )
    
    if not run_cmd(archive_cmd):
        print("⚠️ Archive Failed (likely due to signing). Attempting to build Unsigned IPA...")
        build_unsigned()
        return

    # 5. Export IPA
    print("--- 5. Exporting IPA ---")
    export_plist = create_export_options()
    export_cmd = (
        f"xcodebuild -exportArchive "
        f"-archivePath {ARCHIVE_PATH} "
        f"-exportPath {IPA_EXPORT_PATH} "
        f"-exportOptionsPlist {export_plist} "
        f"-allowProvisioningUpdates"
    )
    
    if run_cmd(export_cmd):
        print(f"\n✅ SUCCESS! IPA generated at:")
        print(f"{IPA_EXPORT_PATH}/WebDriverAgentRunner.ipa")
    else:
        print("❌ Export Failed.")

def build_unsigned():
    print("--- Building Unsigned .app ---")
    
    # 0. Clean Environment
    env = os.environ.copy()
    # Unset variables that might affect clang
    for k in ['C_INCLUDE_PATH', 'CPLUS_INCLUDE_PATH', 'OBJC_INCLUDE_PATH', 'LIBRARY_PATH', 'CPATH']:
        if k in env:
            del env[k]

    # 1. Nuke DerivedData
    derived_data = os.path.join(BUILD_DIR, "DerivedData")
    if os.path.exists(derived_data):
        print(f"Removing DerivedData at {derived_data}")
        run_cmd(f"rm -rf {derived_data}")

    # Build wrapper app with forced settings
    # We override HEADER_SEARCH_PATHS for UITestingUITests by passing it to xcodebuild? 
    # No, that overrides it for ALL targets including Lib (which breaks Vendor).
    # So we only override non-path settings.
    
    build_cmd = (
        f"xcodebuild build "
        f"-project WebDriverAgent.xcodeproj "
        f"-scheme {SCHEME_NAME} "
        f"-configuration Debug "
        f"-destination 'generic/platform=iOS' "
        f"-derivedDataPath {derived_data} "
        f"CODE_SIGN_IDENTITY=\"\" CODE_SIGNING_REQUIRED=NO "
        f"CODE_SIGNING_ALLOWED=NO "
        f"CLANG_CXX_LANGUAGE_STANDARD=\"gnu++14\" "
        f"CLANG_CXX_LIBRARY=\"libc++\" "
        f"ALWAYS_SEARCH_USER_PATHS=NO"
    )
    
    # We execute with modified env
    print(f"Executing: {build_cmd}")
    try:
        subprocess.check_call(build_cmd, shell=True, cwd=PROJECT_DIR, env=env)
    except subprocess.CalledProcessError as e:
        print(f"❌ Build Failed: {e}")
        return

    # Find the built app
    app_path = os.path.join(derived_data, "Build/Products/Debug-iphoneos/WebDriverAgentRunner-Runner.app")
    
    if not os.path.exists(app_path):
        print(f"❌ Could not find app at {app_path}")
        # Try to find it anywhere
        found = False
        for root, dirs, files in os.walk(derived_data):
            if "WebDriverAgentRunner-Runner.app" in dirs:
                app_path = os.path.join(root, "WebDriverAgentRunner-Runner.app")
                found = True
                break
        if not found:
            return

    # Package
    print("--- Packaging IPA ---")
    payload_dir = os.path.join(BUILD_DIR, "Payload")
    if os.path.exists(payload_dir):
        run_cmd(f"rm -rf {payload_dir}")
    os.makedirs(payload_dir)
    
    run_cmd(f"cp -r {app_path} {payload_dir}/")
    
    ipa_path = os.path.join(BUILD_DIR, "WDA_Unsigned.ipa")
    run_cmd(f"cd {BUILD_DIR} && zip -r WDA_Unsigned.ipa Payload")
    
    print(f"\n✅ SUCCESS! Unsigned IPA generated at:")
    print(f"{ipa_path}")
    print("NOTE: You must resign this IPA using Cydia Impactor, AltStore, or codesign before installing.")

if __name__ == "__main__":
    main()
