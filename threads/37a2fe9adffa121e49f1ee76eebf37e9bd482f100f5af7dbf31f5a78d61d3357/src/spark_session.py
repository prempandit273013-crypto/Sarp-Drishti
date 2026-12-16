"""SparkSession factory with a little bit of environment help.

PySpark needs a JVM. If JAVA_HOME is not set but a JDK was unpacked into
``tools/`` (useful on machines without admin rights, and how CI runs here),
point JAVA_HOME at it automatically.
"""
import glob
import os
import sys
from pathlib import Path

from pyspark.sql import SparkSession

from src.config import BASE_DIR, SPARK_DRIVER_MEMORY


def ensure_java() -> None:
    if os.environ.get("JAVA_HOME") and Path(os.environ["JAVA_HOME"], "bin").exists():
        return
    candidates = sorted(glob.glob(str(BASE_DIR / "tools" / "jdk-*")))
    for candidate in candidates:
        if Path(candidate, "bin", "java").exists():
            os.environ["JAVA_HOME"] = candidate
            os.environ["PATH"] = str(Path(candidate, "bin")) + os.pathsep + os.environ.get("PATH", "")
            return
    # nothing found: let Spark report its usual error with a clear hint
    print(
        "WARNING: JAVA_HOME is not set and no JDK was found in tools/.\n"
        "         Install a JDK 17 (https://adoptium.net) or set JAVA_HOME.",
        file=sys.stderr,
    )


def get_spark(app_name: str = "RetailPulse", memory: str | None = None) -> SparkSession:
    ensure_java()
    master = os.getenv("SPARK_MASTER", "local[*]")
    spark = (
        SparkSession.builder.appName(app_name)
        .master(master)
        .config("spark.driver.memory", memory or SPARK_DRIVER_MEMORY)
        .config("spark.sql.shuffle.partitions", os.getenv("SPARK_SHUFFLE_PARTITIONS", "8"))
        .config("spark.sql.parquet.compression.codec", "snappy")
        .config("spark.ui.showConsoleProgress", "false")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.adaptive.enabled", "true")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark
