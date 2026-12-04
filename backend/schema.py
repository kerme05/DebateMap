"""Run python -m backend.schema to emit the Draft 2020-12 client contract."""
import json
from typing import Annotated, Literal, Union

from pydantic import Field, TypeAdapter, create_model

from .models import AnalyzeRequest, FRAMES, Problem, RoundRequest, Wire


def schema():
    types = {"analyze_request": AnalyzeRequest, "roundtable_request": RoundRequest,
             "http_error": Problem, **FRAMES}
    envelopes = tuple(create_model(f"Envelope_{name}", __base__=Wire,
                                   event=(Literal[name], ...), data=(model, ...))
                      for name, model in types.items())
    contract = TypeAdapter(Annotated[Union[envelopes], Field(discriminator="event")]).json_schema()
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **contract}


if __name__ == "__main__":
    print(json.dumps(schema(), ensure_ascii=False, indent=2))
