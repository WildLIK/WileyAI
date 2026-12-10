from pathlib import Path
import subprocess


def test_model_resource_policy(tmp_path):
    root = Path(__file__).resolve().parents[1]
    source = root / "android/app/src/main/java/ru/wildlik/wileyai/mobile/ModelResourcePolicy.java"
    probe = root / "tests/android/ModelResourcePolicyProbe.java"
    subprocess.run(["javac", "-d", str(tmp_path), str(source), str(probe)], check=True)
    subprocess.run(["java", "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.ModelResourcePolicyProbe"], check=True)
