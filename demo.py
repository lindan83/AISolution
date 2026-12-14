import os

for root, dirs, files in os.walk("/Users/lindan/app"):
    print("root: ", root)
    print("dirs: ", dirs)
    print("files: ", files)