# Small base image -- we don't need a full OS, just Python + libs
FROM python:3.11-slim

WORKDIR /app

# Install dependencies first, separately from the code.
# Docker caches this layer, so re-running "docker build" after only
# changing train.py/models.py/features.py won't re-install everything
# from scratch -- only the final COPY step reruns, which is much faster.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Now copy the actual code
COPY src/ ./src/

# AWS Batch will override these with real values (S3 paths etc.) at
# job-submission time, but having defaults means you can test the image
# locally with "docker run <image>" and no extra arguments.
ENV MODEL_NAME=lightgbm
ENV REGION=bay_of_bengal
ENV INPUT_CSV=/data/input.csv
ENV OUTPUT_DIR=/data/out

ENTRYPOINT ["python", "src/train.py"]
CMD ["--model", "lightgbm", "--region", "bay_of_bengal", \
     "--input-csv", "/data/input.csv", "--output-dir", "/data/out"]
