FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SCOPE_HOME=/state
WORKDIR /code
RUN apt-get update && apt-get install --no-install-recommends -y ngspice libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --create-home scope && mkdir -p /state && chown scope:scope /state
USER scope
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py demo && python manage.py manuals && waitress-serve --port=8471 scope.wsgi:application"]
