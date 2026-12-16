import json, plistlib, platform, subprocess

print(platform.mac_ver()[0])
for obj in [{"empty": {}, "nested": {"name": "雪"}, "name": "测试 & <>"}, {"empty": [], "flag": False, "count": 0}, {"nested": {"name":"é"}}]:
    xml = subprocess.check_output(["/usr/bin/plutil", "-convert", "xml1", "-o", "-", "-"], input=json.dumps(obj, ensure_ascii=False).encode())
    assert plistlib.loads(xml) == obj
    r = subprocess.run(["/usr/bin/plutil", "-extract", "name", "raw", "-expect", "string", "-o", "-", "-"], input=xml, capture_output=True)
    assert (r.returncode == 0) == ("name" in obj)
    if "name" in obj:
        assert r.stdout.decode().strip() == obj["name"]
    print("OK", sorted(obj), r.returncode)
