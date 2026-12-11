# syntax=docker/dockerfile:1
FROM python:3.14-slim-trixie AS tools
COPY tools/requirements.txt /tools/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore -r /tools/requirements.txt

FROM tools AS gen
COPY --from=contract . /contract
RUN mkdir -p /gen && datamodel-codegen --input /contract/contract.json --input-file-type jsonschema \
      --output-model-type msgspec.Struct --target-python-version 3.14 --disable-timestamp \
      --use-standard-collections --use-union-operator --output /gen/contract.py

FROM scratch AS gen-out
COPY --from=gen /gen/ /

FROM tools AS build
WORKDIR /src
COPY caller.py ./
COPY --from=gen /gen/contract.py contract.py
RUN mypy --strict caller.py contract.py

FROM python:3.14-slim-trixie
RUN pip install --no-cache-dir --root-user-action=ignore msgspec==0.23.0
COPY --from=build /src/caller.py /src/contract.py /app/
USER nobody
CMD ["python", "/app/caller.py"]
