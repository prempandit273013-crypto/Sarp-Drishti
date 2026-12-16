"""RetailPulse orchestrator - runs every stage in order as its own Spark job.

    python run_pipeline.py                 # full run (~1.5M transactions)
    python run_pipeline.py --rows 200000   # quick demo run
    python run_pipeline.py --skip-generate # reuse the existing raw data

Then:  streamlit run src/dashboard.py
"""
import argparse
import subprocess
import sys
import time

STAGES = [
    ("generate", "src.generate_data", "Generate synthetic raw retail data"),
    ("clean", "src.clean", "Clean, validate, write quality report"),
    ("analyze", "src.analyze", "Spark SQL analytics marts"),
    ("features", "src.features", "Engineer forecasting features"),
    ("train", "src.train", "Train + evaluate GBT forecaster"),
    ("predict", "src.predict", "Score and write serving tables"),
]


def run_stage(module: str, extra: list[str]) -> float:
    started = time.time()
    result = subprocess.run([sys.executable, "-m", module, *extra], check=False)
    if result.returncode != 0:
        raise SystemExit(f"stage {module} failed with exit code {result.returncode}")
    return time.time() - started


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the RetailPulse pipeline")
    parser.add_argument("--rows", type=int, default=None, help="transactions to generate")
    parser.add_argument("--skip-generate", action="store_true", help="keep existing raw data")
    parser.add_argument("--from", dest="start_at", default=None, help="start from this stage")
    args = parser.parse_args(argv)

    print("=" * 68)
    print("RetailPulse pipeline")
    print("=" * 68)

    timings = []
    active = args.start_at is None
    for key, module, description in STAGES:
        if args.start_at and key == args.start_at:
            active = True
        if not active:
            continue
        if key == "generate" and args.skip_generate:
            print(f"[skip] {key}")
            continue

        print(f"\n▶ {key:<9} {description}")
        extra = [f"--rows={args.rows}"] if (key == "generate" and args.rows) else []
        elapsed = run_stage(module, extra)
        timings.append((key, elapsed))
        print(f"✔ {key} finished in {elapsed:.1f}s")

    print("\n" + "=" * 68)
    print("Done. Stage timings:")
    for key, elapsed in timings:
        print(f"  {key:<9} {elapsed:6.1f}s")
    total = sum(t for _, t in timings)
    print(f"  {'total':<9} {total:6.1f}s")
    print("\nStart the dashboard:  streamlit run src/dashboard.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
