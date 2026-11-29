"""Create a local Power BI project from the path-neutral source template."""
from pathlib import Path
import shutil
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "__PRICECATCHER_DASHBOARD_DIR__"
def materialize(root):
    template = root / "powerbi/template"
    target = root / "outputs/powerbi_portable"
    if target.exists():
        raise FileExistsError("Portable copy already exists; open it instead of overwriting.")
    data = (root / "outputs/dashboard").resolve()
    for name in ("Cases","History","BannerEvidence","OutletEvidence","ReplayWorkload","FollowupOutcomes","Sensitivity"):
        if not (data / (name+".csv")).is_file():
            raise FileNotFoundError(data / (name+".csv"))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/"project"
        shutil.copytree(template,stage)
        count=0
        for f in stage.rglob("*.tmdl"):
            text=f.read_text(encoding="utf-8-sig")
            n=text.count(TOKEN)
            if n:
                text=text.replace(TOKEN,str(data).replace('"','""').replace('#(','#(#)('))
                f.write_text(text,encoding="utf-8")
                count+=n
        if count!=7 or not (stage/"PriceCatcher.pbip").is_file():
            raise RuntimeError(f"Expected seven data paths, found {count}")
        stage.rename(target)
    print("PASS: seven data paths configured. Open outputs/powerbi_portable/PriceCatcher.pbip")
if __name__=="__main__":
    if os.name!="nt": raise SystemExit("Power BI Desktop requires Windows.")
    materialize(ROOT)
