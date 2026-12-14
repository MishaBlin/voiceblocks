# Reproducible graph-building toolchain for vosk-model-ru-0.42.
# Kaldi comes from the pinned conda-forge package; the shell utilities that are
# not packaged (utils/prepare_lang.sh, utils/mkgraph.sh, Perl helpers) come from
# the pinned upstream commit.
FROM mambaorg/micromamba:1.5.8-bookworm

ARG KALDI_COMMIT=e02e35f0254bb033fab73d1df99fc34123e31d56
ARG KALDI_VERSION=5.5.1172

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl espeak-ng perl bc gawk \
    && rm -rf /var/lib/apt/lists/*

USER mambauser
RUN micromamba install -y -n base -c conda-forge \
        "kaldi=${KALDI_VERSION}" python=3.11 \
    && micromamba clean -a -y

USER root
RUN curl -fsSL "https://github.com/kaldi-asr/kaldi/archive/${KALDI_COMMIT}.tar.gz" \
      | tar -xz -C /opt \
    && mv "/opt/kaldi-${KALDI_COMMIT}" /opt/kaldi

USER mambauser
ENV PATH=/opt/conda/bin:/opt/kaldi/egs/wsj/s5/utils:$PATH
RUN python -m pip install --no-cache-dir vosk==0.3.45

WORKDIR /work
