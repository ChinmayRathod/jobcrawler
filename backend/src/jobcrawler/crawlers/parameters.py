"""Small configuration helpers shared by the provider adapters."""

from copy import deepcopy

from ..models import SearchRequest


def merge_parameters(defaults: dict, overrides: dict | None = None) -> dict:
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("parameters must be a JSON object / Python dictionary")
    result = deepcopy(defaults)
    for key, value in (overrides or {}).items():
        if key not in defaults:
            raise ValueError(f"Unknown crawler parameter: {key}")
        if isinstance(defaults[key], dict):
            if not isinstance(value, dict):
                raise ValueError(f"{key} must be an object")
            result[key] = _merge_dict(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _merge_dict(defaults, overrides):
    result = deepcopy(defaults)
    for key, value in overrides.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = _merge_dict(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def search_request(parameters: dict, **overrides) -> SearchRequest:
    values = {key: parameters[key] for key in
              ("query", "location", "include_remote", "max_jobs", "since_date") if key in parameters}
    values.update({key: value for key, value in overrides.items() if value is not None})
    try:
        request = SearchRequest(**values)
    except TypeError as exc:
        raise ValueError("Invalid search parameter type") from exc
    validate_request(request)
    return request


def validate_request(request: SearchRequest) -> None:
    if not isinstance(request.query, str) or not isinstance(request.location, str):
        raise ValueError("query and location must be strings")
    if type(request.include_remote) is not bool:
        raise ValueError("include_remote must be true or false")
    integer(request.max_jobs, "max_jobs", minimum=1)


def integer(value, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value
