FROM mcr.microsoft.com/playwright/python:v1.45.0-jammy

WORKDIR /app

# Install git, rustc, cargo for B00H0O/cloudflare-solver
RUN apt-get update && \
    apt-get install -y --no-install-recommends git rustc cargo && \
    rm -rf /var/lib/apt/lists/*

# Clone and build B00H0O/cloudflare-solver
RUN git clone --depth 1 https://github.com/B00H0O/cloudflare-solver.git /opt/cloudflare-solver && \
    cd /opt/cloudflare-solver && \
    rm -f Cargo.lock && \
    cargo build --release

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy app files
COPY . .

# Render binds to $PORT (default 10000)
EXPOSE 10000

CMD ["python", "app.py"]
