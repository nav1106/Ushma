# Lambda's official base image. Python 3.12 (Amazon Linux 2023) is needed because the
# pinned numpy/pandas/scikit-learn wheels require a newer system library than Python 3.11's image has.
FROM public.ecr.aws/lambda/python:3.12

COPY requirements.txt .
RUN pip install -r requirements.txt --target "${LAMBDA_TASK_ROOT}"

COPY src/hw_data.py ${LAMBDA_TASK_ROOT}
COPY src/hw_models.py ${LAMBDA_TASK_ROOT}
COPY src/hw_metrics.py ${LAMBDA_TASK_ROOT}
COPY src/hw_threshold.py ${LAMBDA_TASK_ROOT}
COPY src/training.py ${LAMBDA_TASK_ROOT}
COPY src/forecast_store.py ${LAMBDA_TASK_ROOT}
COPY src/forecast_handler.py ${LAMBDA_TASK_ROOT}

CMD ["forecast_handler.handler"]
