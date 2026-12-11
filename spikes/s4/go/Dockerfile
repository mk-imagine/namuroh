# syntax=docker/dockerfile:1
# Build context: this folder. Named context "contract": the contract folder.
FROM golang:1.27-trixie AS tools
RUN --mount=type=cache,target=/root/go/pkg/mod go install github.com/atombender/go-jsonschema@v0.24.1
# exhaustruct 4.0.0 pins golang.org/x/tools 0.35.0, which can't read Go 1.27's
# package data ("package without types"). Build it with a newer x/tools.
RUN --mount=type=cache,target=/root/go/pkg/mod mkdir /x && cd /x && go mod init x >/dev/null 2>&1 \
 && go get github.com/GaijinEntertainment/go-exhaustruct/v4/cmd/exhaustruct@v4.0.0 golang.org/x/tools@v0.54.0 \
 && go build -o /go/bin/exhaustruct github.com/GaijinEntertainment/go-exhaustruct/v4/cmd/exhaustruct

FROM tools AS gen
COPY --from=contract . /contract
RUN mkdir -p /gen && go-jsonschema --package contract --tags json --output /gen/contract.go /contract/contract.json

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM golang:1.27-trixie AS build
WORKDIR /src
COPY go.mod main.go ./
COPY --from=gen /gen/contract.go contract/contract.go
RUN CGO_ENABLED=0 go vet ./... && CGO_ENABLED=0 go build -trimpath -o /svc . \
 && go list -deps -f '{{if not .Standard}}{{.ImportPath}}{{end}}' ./... > /deps.txt

# Every contract struct the service builds must set every field, so a new
# required field fails here instead of going out as a zero value.
FROM tools AS lint
WORKDIR /src
COPY go.mod main.go ./
COPY --from=gen /gen/contract.go contract/contract.go
RUN exhaustruct -include-rx 's4/svc-go/contract\..*' ./...

FROM gcr.io/distroless/static-debian13:nonroot
COPY --from=build /svc /svc
ENTRYPOINT ["/svc"]
