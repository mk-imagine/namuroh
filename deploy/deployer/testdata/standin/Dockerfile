# The deployer test's stand-in image (test.sh). VERSION is the "Keycloak"
# version its label carries; BUILD makes another digest at the same version.
FROM busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478
ARG VERSION BUILD=1
COPY --chmod=755 standin.sh /standin.sh
RUN echo "$VERSION" > /version && echo "$BUILD" > /build
LABEL org.opencontainers.image.version=$VERSION
ENTRYPOINT ["/standin.sh"]
