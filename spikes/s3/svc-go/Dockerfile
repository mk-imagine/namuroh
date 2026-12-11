# S3 hello service in Go (A and C). Throwaway.
FROM golang:1.27-trixie AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /svc .

FROM gcr.io/distroless/static-debian13:nonroot
COPY --from=build /svc /svc
EXPOSE 8000
ENTRYPOINT ["/svc"]
