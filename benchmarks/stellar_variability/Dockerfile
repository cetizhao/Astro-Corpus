FROM python:3.12-slim
WORKDIR /opt
COPY *.py /opt/benchmarks/stellar_variability/
ENTRYPOINT ["python", "-B", "-m", "benchmarks.stellar_variability", "reference-stdio"]
