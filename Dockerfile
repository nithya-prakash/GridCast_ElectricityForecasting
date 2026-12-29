# Local Spark + Delta (Spark needs Java, so it runs in a container).
FROM python:3.12-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-21-jre-headless \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home spark
COPY requirements-spark.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
USER spark
# Download the Delta jars once, at build time.
RUN python -c "from delta import configure_spark_with_delta_pip as c; from pyspark.sql import SparkSession as S; c(S.builder.master('local[1]')).getOrCreate().stop()"
WORKDIR /work
ENV PYTHONPATH=/work/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
