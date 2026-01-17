from pbxproj import XcodeProject
import os

def get_disk_files(root_dirs):
    disk_files = {}
    for root_dir in root_dirs:
        for root, dirs, files in os.walk(root_dir):
            if 'Pods' in root: continue
            for file in files:
                if file.endswith(('.h', '.m', '.c', '.swift')):
                    rel_path = os.path.join(root, file)
                    disk_files[file] = rel_path
    return disk_files

def main():
    root_dirs = ['WebDriverAgentLib', 'WebDriverAgentRunner']
    disk_files = get_disk_files(root_dirs)
    
    project = XcodeProject.load('WebDriverAgent.xcodeproj/project.pbxproj')
    
    # Get project files using get_files_by_name
    project_files = set()
    for filename in disk_files.keys():
        files = project.get_files_by_name(filename)
        if files:
            project_files.add(filename)
    
    # Compare
    missing_from_project = []
    found_in_project = []
    
    for filename, path in sorted(disk_files.items()):
        if filename in project_files:
            found_in_project.append(filename)
        else:
            missing_from_project.append((filename, path))
    
    print("=" * 60)
    print("XCODE PROJECT FILE VERIFICATION REPORT")
    print("=" * 60)
    print(f"\nTotal files on disk: {len(disk_files)}")
    print(f"Files found in project: {len(found_in_project)}")
    print(f"Files MISSING from project: {len(missing_from_project)}")
    
    if missing_from_project:
        print("\n❌ MISSING FILES:")
        for filename, path in missing_from_project:
            print(f"  - {path}")
    else:
        print("\n✅ All source files are properly added to the Xcode project!")
    
    print("\n" + "=" * 60)

if __name__ == "__main__":
    main()
