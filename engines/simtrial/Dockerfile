# The base image is pinned by registry digest. Rebuilt images can still differ if
# CRAN dependency resolution changes; official cohorts must bind the resulting
# image ID and retain the image/SBOM, rather than trusting this Dockerfile alone.
FROM rocker/r-ver@sha256:03b023fbf7b1b24ac1bb8b2ac5fd7e15a767e67b40ff50c155e328110981c2aa

ARG SIMTRIAL_URL=https://cran.r-project.org/src/contrib/simtrial_1.0.2.tar.gz
ARG SIMTRIAL_SHA256=db3e3c5f582bbc019e4a8c02b40932547d4232de7ed8d3ca73c0b037b4c6b706

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && Rscript -e 'install.packages(c("jsonlite", "Rcpp", "data.table", "doFuture", "foreach", "future", "mvtnorm", "survival"), repos="https://cloud.r-project.org", Ncpus=2)' \
    && curl --fail --location --silent --show-error "$SIMTRIAL_URL" --output /tmp/simtrial.tar.gz \
    && echo "$SIMTRIAL_SHA256  /tmp/simtrial.tar.gz" | sha256sum --check --strict \
    && R CMD INSTALL /tmp/simtrial.tar.gz \
    && rm /tmp/simtrial.tar.gz \
    && Rscript -e 'stopifnot(as.character(packageVersion("simtrial")) == "1.0.2")'

WORKDIR /opt/simreplay
COPY src/simreplay/adapters/simtrial_runner.R /opt/simreplay/simtrial_runner.R
COPY src/simreplay/adapters/simtrial_design_runner.R /opt/simreplay/simtrial_design_runner.R

ENTRYPOINT ["Rscript", "--vanilla", "/opt/simreplay/simtrial_runner.R"]
