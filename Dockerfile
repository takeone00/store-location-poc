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
# 데이터 생성·적재·학습에 쓰는 코드만 먼저 복사한다. 화면(web/)·API(src/slp/api, app)만 바뀐 배포는
# 아래 RUN 층을 캐시에서 재사용해 생성·학습을 건너뛴다 (무료 빌드에서 15~20분 절약).
COPY --chown=user config ./config
COPY --chown=user docs ./docs
COPY --chown=user src/slp/__init__.py src/slp/config.py ./src/slp/
COPY --chown=user src/slp/adapters ./src/slp/adapters
COPY --chown=user src/slp/ingest ./src/slp/ingest
COPY --chown=user src/slp/pipeline ./src/slp/pipeline
COPY --chown=user src/slp/geo ./src/slp/geo
COPY --chown=user src/slp/features ./src/slp/features
COPY --chown=user src/slp/models ./src/slp/models
COPY --chown=user src/slp/causal ./src/slp/causal
RUN uv sync --frozen --no-dev \
    && uv run --no-dev slp-generate \
    && uv run --no-dev slp-build \
    && uv run --no-dev slp-train \
    && cp docs/model_report.md /tmp/model_report.md
# 나머지(API·화면·미리 계산본). 저장소의 docs가 덮어쓰므로 방금 만든 모델 리포트를 되돌려 놓는다.
COPY --chown=user . .
RUN cp /tmp/model_report.md docs/model_report.md
# 효과측정 미리 계산본은 precomputed/effect_cache.json으로 저장소에 들어 있다 (빌드 시간 절약)

EXPOSE 7860
CMD ["uv", "run", "--no-dev", "--no-sync", "slp-api"]
