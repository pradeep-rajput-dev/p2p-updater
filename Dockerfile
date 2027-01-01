FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py subscriptions.py manage.py migrate_sql.py razorpay_billing.py ./
CMD ["python", "-u", "bot.py"]
