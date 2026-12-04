# Hugging Face Spaces (Docker SDK)용 이미지. 합성 데이터 생성·DB 적재·모델 학습을 빌드 때 끝내 두고 API만 띄운다.
FROM python:3.12-slim

# libgomp1: LightGBM, fonts-nanum: PDF 리포트 한글
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 fonts-nanum \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

# HF Spaces는 uid 1000으로 실행한다 (후보지 저장이 DuckDB에 쓰므로 앱 폴더 쓰기 권한 필요)
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PYTHONUTF8=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 \
    SLP_HOST=0.0.0.0 PORT=7860 MPLCONFIGDIR=/tmp/mpl
WORKDIR /home/user/app

COPY --chown=user pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=user . .
RUN uv sync --frozen --no-dev \
    && uv run --no-dev slp-generate \
    && uv run --no-dev slp-build \
    && uv run --no-dev slp-train
# 효과측정 미리 계산본은 precomputed/effect_cache.json으로 저장소에 들어 있다 (빌드 시간 절약)

EXPOSE 7860
CMD ["uv", "run", "--no-dev", "--no-sync", "slp-api"]
