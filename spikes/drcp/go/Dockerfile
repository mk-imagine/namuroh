FROM golang:1.27-trixie AS build
WORKDIR /src
COPY go.mod go.sum ./
COPY *.go ./
RUN go mod download && CGO_ENABLED=0 go build -trimpath -o /drcp .
FROM gcr.io/distroless/static-debian13:nonroot
COPY --from=build /drcp /drcp
ENTRYPOINT ["/drcp"]
