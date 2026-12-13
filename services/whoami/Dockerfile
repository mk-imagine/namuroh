# whoami, the skeleton's one service (#88). Build context: this folder, with
# contracts/whoami as the named context "contract" (ADR 0012). Stages:
#   gen, gen-out  whoami's types from the contract (#85)
#   test          go vet and the unit tests
#   lint          exhaustruct on the contract types whoami builds (ADR 0008)
#   test-db       the database tests' binary, run by test-db.sh
#   build, the last (default) stage: the service
FROM golang:1.27-trixie@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS tools
RUN --mount=type=cache,target=/root/go/pkg/mod go install github.com/atombender/go-jsonschema@v0.24.1
# exhaustruct 4.0.0, with two workarounds:
# - it pins golang.org/x/tools 0.35.0, which can't read Go 1.27's package data
#   ("package without types"), so it is built with 0.54.0 (ADR 0008);
# - its command compiles -i and -e before parsing them, so both are ignored and
#   every struct literal is checked. This main passes the patterns, from
#   EXHAUSTRUCT_INCLUDE (one regex), through the analyzer's Config instead.
RUN --mount=type=cache,target=/root/go/pkg/mod mkdir /x && cd /x && go mod init x >/dev/null 2>&1 \
 && go get github.com/GaijinEntertainment/go-exhaustruct/v4@v4.0.0 golang.org/x/tools@v0.54.0 \
 && printf '%s\n' \
      'package main' \
      'import (' \
      '	"os"' \
      '	"github.com/GaijinEntertainment/go-exhaustruct/v4/analyzer"' \
      '	"golang.org/x/tools/go/analysis/singlechecker"' \
      ')' \
      'func main() {' \
      '	a, err := analyzer.NewAnalyzer(analyzer.Config{IncludeRx: []string{os.Getenv("EXHAUSTRUCT_INCLUDE")}})' \
      '	if err != nil {' \
      '		panic(err)' \
      '	}' \
      '	singlechecker.Main(a)' \
      '}' > main.go \
 && go mod tidy >/dev/null 2>&1 && go build -o /go/bin/exhaustruct . && cd / && rm -rf /x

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

# The sources, with the types generated from the contract, never the
# committed copy (ADR 0008).
FROM tools AS src
WORKDIR /src
COPY go.mod go.sum ./
RUN --mount=type=cache,target=/root/go/pkg/mod go mod download
COPY *.go ./
COPY internal/ internal/
COPY --from=gen /gen/contract/ contract/

# gofmt, go vet (the database tests included), then the unit tests with the
# race detector.
FROM src AS test
RUN --mount=type=cache,target=/root/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    test -z "$(gofmt -l . | tee /dev/stderr)" \
 && go vet ./... && go vet -tags oracle ./... && go test -race -count=1 ./...

# Every contract struct whoami builds sets every field, so a new required
# field fails here instead of going out as a zero value (ADR 0008, rule 1).
FROM src AS lint
RUN --mount=type=cache,target=/root/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    EXHAUSTRUCT_INCLUDE='github\.com/mk-imagine/namuroh/services/whoami/contract\..*' \
    exhaustruct -test=false ./...

# The database tests (db_test.go), compiled; test-db.sh runs them against
# Oracle Free with the repository's migrations applied.
FROM src AS test-db-build
RUN --mount=type=cache,target=/root/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go test -c -tags oracle -o /whoami-db.test .
FROM gcr.io/distroless/static-debian13:nonroot@sha256:8ce6dd87e9823c5b48dcfb2c8604714ccb351ce59607327bcc4957448da279b5 AS test-db
COPY --from=test-db-build /whoami-db.test /whoami-db.test
ENTRYPOINT ["/whoami-db.test", "-test.v", "-test.count=1"]

FROM src AS build
RUN --mount=type=cache,target=/root/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /whoami .

# The service: one static binary, run as a non-root user. It listens on 8080.
FROM gcr.io/distroless/static-debian13:nonroot@sha256:8ce6dd87e9823c5b48dcfb2c8604714ccb351ce59607327bcc4957448da279b5 AS runtime
COPY --from=build /whoami /whoami
EXPOSE 8080
ENTRYPOINT ["/whoami"]
