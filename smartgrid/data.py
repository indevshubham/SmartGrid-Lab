from argparse import ArgumentParser
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError
import ssl
import subprocess
from shutil import copyfileobj
from hashlib import file_digest
import pandas as pd

REV = "9b97ccbe90096aff42ed4fd6493bf7ae692d7118"
BASE = f"https://media.githubusercontent.com/media/buds-lab/building-data-genome-project-2/{REV}/data/"
METER_SHA256 = "b6ffc9b4dfcefe5c753594730a08ae822b0d50fec6815abb8f185591e6c630a3"

def verified(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest() == METER_SHA256
METERS = "meters/cleaned/electricity_cleaned.csv"

def retrieve(url, path):
    if path.exists() and verified(path):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".part")
    try:
        try:
            with urlopen(Request(url, headers={"User-Agent":"SmartGridLab/1.0"}), timeout=90) as inp, temp.open("wb") as out:
                copyfileobj(inp, out)
        except URLError as error:
            if not isinstance(error.reason, ssl.SSLCertVerificationError):
                raise
            # Some macOS Python installations do not load the system trust store.
            # The operating system’s curl still verifies TLS; never disable verification.
            subprocess.run(["curl","--fail","--silent","--show-error","--location","--retry","2",
                            "--max-time","180","--output",str(temp),url],check=True)
        if not verified(temp):
            raise ValueError("Downloaded data did not match the pinned upstream SHA-256.")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path

def main():
    p = ArgumentParser(description="Prepare actual Building Data Genome 2 readings.")
    p.add_argument("--source", type=Path, help="Optional local copy of the upstream wide CSV.")
    p.add_argument("--output", type=Path, default=Path("data/bdg2_subset.csv.gz"))
    p.add_argument("--meters", type=int, default=8)
    a = p.parse_args()
    if not 1 <= a.meters <= 200:
        p.error("--meters must be between 1 and 200")
    source = a.source or retrieve(BASE + METERS, Path("data/cache/electricity_cleaned.csv"))
    headers = pd.read_csv(source, nrows=0).columns
    if "timestamp" not in headers:
        raise ValueError("Expected BDG2 wide CSV with a timestamp column.")
    candidates = sorted(set(headers) - {"timestamp"})
    training_columns = pd.read_csv(source, usecols=["timestamp", *candidates[: min(len(candidates), max(a.meters * 5, 40))]])
    training_columns["timestamp"] = pd.to_datetime(training_columns["timestamp"], errors="coerce")
    early = training_columns.loc[training_columns.timestamp < "2017-01-01"]
    selected = []
    for name in training_columns.columns.drop("timestamp"):
        z = pd.to_numeric(early[name], errors="coerce").clip(lower=0)
        if z.notna().mean() >= .90 and z.median() > 0 and z.quantile(.9) > z.quantile(.1):
            selected.append(name)
        if len(selected) == a.meters:
            break
    if len(selected) != a.meters:
        raise ValueError(f"Only {len(selected)} meters met the pre-2017 data coverage and variation requirements.")
    frame = training_columns[["timestamp", *selected]].melt(id_vars="timestamp", var_name="meter", value_name="kwh").dropna()
    frame = frame.loc[frame.kwh.ge(0)].sort_values(["meter","timestamp"])
    a.output.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(a.output, index=False)
    print(f"Prepared {len(frame):,} real hourly readings across {len(selected)} meters: {a.output}")

if __name__ == "__main__":
    main()

