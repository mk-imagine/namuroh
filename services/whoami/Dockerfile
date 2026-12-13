# whoami, the skeleton's one service (#88). Build context: this folder, with
# contracts/whoami as the named context "contract" (ADR 0012). For now it holds
# the generation of whoami's types (#85) and the tests of its helper package
# (#38); the build, lint and runtime stages come with the service's code.
FROM golang:1.27-trixie@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS tools
RUN --mount=type=cache,target=/root/go/pkg/mod go install github.com/atombender/go-jsonschema@v0.24.1

# ADR 0008's Go settings. --capitalization (#46) makes fields read ID and
# NamurohUID, not Id and NamurohUid; it matches whole words only.
FROM tools AS gen
COPY --from=contract contract.json /contract/contract.json
RUN mkdir -p /gen/contract && go-jsonschema --package contract --tags json \
      --capitalization API --capitalization ID --capitalization UID --capitalization URL \
      --output /gen/contract/contract.go /contract/contract.json

# The generated files, at their committed paths in this folder. The contracts
# check (tools/contracts/check.sh) compares them.
FROM scratch AS gen-out
COPY --from=gen /gen/ /

# go vet, then the tests with the race detector, against the types generated
# from the contract, never the committed copy (ADR 0008).
FROM tools AS test
WORKDIR /src
COPY go.mod go.sum ./
RUN --mount=type=cache,target=/root/go/pkg/mod go mod download
COPY internal/ internal/
COPY --from=gen /gen/contract/ contract/
RUN --mount=type=cache,target=/root/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    go vet ./... && go test -race -count=1 ./...
