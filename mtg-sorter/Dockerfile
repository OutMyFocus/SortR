# The MTG scanner web app as a Docker image, for a home server (Unraid, Synology, any Docker
# host) and for the sorter's Raspberry Pi 5. Data (card database, collection, settings)
# lives in /data; mount a folder there so it survives updates.
#
#   docker compose up -d                      # from this folder (see docker-compose.yml)
#   open http://<server>:5000
#
# Two flavours, picked by the platform it's built for (GitHub builds both, see
# .github/workflows/mtg-sorter-image.yml):
#   amd64  a server: no camera or sorter hardware. You scan with your phone's or computer's
#          camera from the Scan page, or upload photos. Setting it up on Unraid: deploy/UNRAID.md.
#   arm64  the Pi: Raspberry Pi OS's camera, GPIO and vcgencmd packages, so the Pi camera,
#          servo board, feeder and light bars work from inside the container. The Pi runs it
#          with deploy/mtg-sorter-docker.service (switch with: mtg docker on). See deploy/PI_DOCKER.md.

# Set by docker buildx to amd64 or arm64; picks the base below.
ARG TARGETARCH

# --- amd64: plain Python ----------------------------------------------------------------
FROM python:3.12-slim AS base-amd64

# --- arm64: Debian with the Raspberry Pi repository, like Raspberry Pi OS ---------------
# picamera2 and libcamera only come as Raspberry Pi OS packages (not from pip), so this
# flavour uses the system Python and a venv that can see them (--system-site-packages).
# gcc and python3-dev: Adafruit-Blinka-Raspberry-Pi-PWM (for the servo board) has no
# ready-made wheel for this Python, so pip compiles it.
FROM debian:trixie-slim AS base-arm64
ENV DEBIAN_FRONTEND=noninteractive
# The Raspberry Pi repository's signing key, from its raspberrypi-archive-keyring 2025.1
# package (the old raspberrypi.gpg.key download uses SHA-1, which trixie's apt refuses).
COPY docker/raspberrypi-archive-keyring.pgp /usr/share/keyrings/raspberrypi-archive-keyring.pgp
RUN echo "deb [signed-by=/usr/share/keyrings/raspberrypi-archive-keyring.pgp] http://archive.raspberrypi.com/debian trixie main" \
       > /etc/apt/sources.list.d/raspi.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       ca-certificates \
       python3 python3-venv python3-pip \
       python3-picamera2 python3-libcamera \
       python3-gpiozero python3-lgpio python3-rpi-lgpio \
       raspi-utils-core \
       gcc python3-dev \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv --system-site-packages /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    LG_WD=/tmp

# --- the app, the same for both ---------------------------------------------------------
FROM base-${TARGETARCH}

# OPENCV_IO_MAX_IMAGE_PIXELS: a picture sent to the app bigger than 60 MP is refused before
# it's decoded (a small file can claim a huge picture and fill the memory).
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MTG_DATA_DIR=/data \
    MTG_IN_DOCKER=1 \
    OPENCV_LOG_LEVEL=ERROR \
    OPENCV_IO_MAX_IMAGE_PIXELS=60000000

WORKDIR /app

# Tesseract reads the small print at the bottom of a card (mtgscanner/collector_line.py).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# The headless OpenCV build has no window code, so the image needs no X11 or OpenGL libraries.
# RapidOCR asks for the full opencv-python, which would then fail to load without libGL:
# it is taken out again and the headless one put back over it (they share the cv2 folder).
COPY requirements.txt .
RUN sed -i 's/^opencv-python>/opencv-python-headless>/' requirements.txt \
    && pip install -r requirements.txt \
    && if pip show opencv-python >/dev/null 2>&1; then \
         pip uninstall -y opencv-python \
         && pip install --force-reinstall --no-deps "$(grep '^opencv-python-headless' requirements.txt)"; \
       fi \
    && python -c "import cv2, onnxruntime; print('cv2', cv2.__version__, 'onnxruntime', onnxruntime.__version__)" \
    && python -c "from rapidocr import RapidOCR; RapidOCR()"     # its line-reading models, fetched now and kept in the image

# Which commit of main the image was built from (shown on the Maintenance page). Set after
# the packages so a new commit doesn't make them install again.
ARG MTG_VERSION=""
ENV MTG_VERSION=${MTG_VERSION}

COPY . .

VOLUME /data
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/health', timeout=4)" || exit 1

CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "5000"]
