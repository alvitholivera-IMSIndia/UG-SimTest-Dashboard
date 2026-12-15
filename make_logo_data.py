"""Optional: turns a logo image into logo_data.py so the site shows it in the header.
Usage:  python make_logo_data.py logo.jpg      (JPEG, about 20 KB)"""
import base64
import sys

src = sys.argv[1] if len(sys.argv) > 1 else "logo.jpg"
open("logo_data.py", "w").write('LOGO_B64 = "' + base64.b64encode(open(src, "rb").read()).decode() + '"\n')
print("written logo_data.py")
