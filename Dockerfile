# dbmeta production image (multi-stage: vue + python)
# 所有镜像源均可被构建参数覆盖: 默认值对公网用户友好; 内网 CI 通过 --build-arg 走内网源
ARG PY_BASE=python:3.12-slim
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG APT_MIRROR=""

# Stage 1: Build Vue 3 frontend
FROM node:22-alpine AS frontend
ARG NPM_REGISTRY
RUN npm config set registry ${NPM_REGISTRY}

WORKDIR /webui
# 锁文件 + npm ci: 构建版本与本地完全一致 (无锁文件时 npm install 会拉新版本破坏兼容)
COPY src/dbmeta/webui/package.json src/dbmeta/webui/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY src/dbmeta/webui/ ./
RUN npm run build
# 页面真实渲染冒烟: 渲染失败 / Vue 运行时告警都会让镜像构建失败
RUN npm run check:ssr

# Stage 2: Python runtime
FROM ${PY_BASE}
ARG APT_MIRROR

# 可选: 内网构建传 APT_MIRROR=<内网镜像域名> (仅替换主机名, 保持 codename)
RUN if [ -n "${APT_MIRROR}" ]; then \
      if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i -e "s|deb.debian.org|${APT_MIRROR}|g" \
               -e "s|security.debian.org|${APT_MIRROR}|g" \
               /etc/apt/sources.list.d/debian.sources; \
      fi; \
      if [ -f /etc/apt/sources.list ]; then \
        sed -i -e "s|deb.debian.org|${APT_MIRROR}|g" \
               -e "s|security.debian.org|${APT_MIRROR}|g" \
               /etc/apt/sources.list; \
      fi; \
    fi

# pip 源 (内网构建传内网 http 源 + trusted-host)
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=""
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST} \
    LC_ALL=C.UTF-8 \
    TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1

# 非 root 用户 (uid 10001; 基础镜像里若已存在该 uid 则改名复用)
RUN if ! getent passwd 10001 >/dev/null; then \
      useradd -r -u 10001 -g root dbmeta; \
    else \
      usermod -l dbmeta "$(getent passwd 10001 | cut -d: -f1)"; \
    fi \
 && mkdir -p /app /reports \
 && chown -R 10001:0 /app /reports

WORKDIR /app

# 安装 dbmeta + web 依赖 (含 flask-cors)
COPY --chown=10001:0 pyproject.toml ./
COPY --chown=10001:0 src ./src
COPY --chown=10001:0 README.md ./

# 从 frontend stage 复制 vue 产物 (放到源码树, 由 DBMETA_WEBUI_DIST 指向)
COPY --from=frontend --chown=10001:0 /webui/dist /app/src/dbmeta/webui/dist

RUN pip install --no-cache-dir .[web]

# 默认端口 (dbmeta-web 跑 5008)
EXPOSE 5008

# 默认跑 web UI
USER dbmeta
WORKDIR /app

ENV DBMETA_REPORTS_DIR=/reports \
    DBMETA_WEBUI_DIST=/app/src/dbmeta/webui/dist

# 启动 web UI (dbmeta-web entry point from pyproject.toml)
# 用户也可用 `dbmeta` 跑 CLI 子命令 (doctor / list / info / report)
ENTRYPOINT ["dbmeta-web"]
CMD ["--host", "0.0.0.0", "--port", "5008"]
