FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
COPY .devcontainer/requirements.txt /tmp/qa-requirements.txt
COPY --chmod=755 .devcontainer/start-viewer.sh /usr/local/bin/router-viewer
COPY .devcontainer/install-allure.sh /tmp/install-allure.sh
RUN apt-get update && apt-get install -y --no-install-recommends \
        make ca-certificates curl openssl git iproute2 iputils-ping iw dnsutils openssh-client \
        tigervnc-standalone-server novnc websockify xauth x11-utils xfonts-base openbox util-linux \
        default-jre-headless \
    && install -d -m 1777 /tmp/.X11-unix \
    && sh /tmp/install-allure.sh /opt/allure && ln -s /opt/allure/bin/allure /usr/local/bin/allure \
    && pip install --no-cache-dir -r /tmp/qa-requirements.txt \
    && playwright install --with-deps chromium \
    && chmod -R a+rX /opt/browsers \
    && rm -rf /var/lib/apt/lists/* /tmp/allure.tgz \
    && useradd --create-home --shell /bin/bash qa
USER qa
WORKDIR /workspaces/playwright-allure-report
