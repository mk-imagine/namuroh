FROM golang:1.27-trixie AS build
WORKDIR /src
COPY go.mod go.sum ./
COPY *.go ./
RUN go mod download && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /svc .

FROM gcr.io/distroless/static-debian13:nonroot
COPY --from=build /svc /svc
EXPOSE 8080
ENTRYPOINT ["/svc"]
