#!/usr/bin/env python3

"""Validates local inputs required by the Play Policy audit."""

import json


SCHEMA_VERSION = 1


def load_play_store_info(path, expected_package_name=None):
  """Loads and validates a local Play Store declaration JSON file."""
  with open(path, "r", encoding="utf-8") as input_file:
    data = json.load(input_file)

  if not isinstance(data, dict):
    raise ValueError("Play Store input must be a JSON object.")

  errors = []
  if data.get("schema_version") != SCHEMA_VERSION:
    errors.append(f"schema_version must be {SCHEMA_VERSION}")

  package_name = data.get("package_name")
  if not isinstance(package_name, str) or not package_name.strip():
    errors.append("package_name must be a non-empty string")
  elif expected_package_name and package_name != expected_package_name:
    errors.append(
        "package_name does not match the audited application: "
        f"expected {expected_package_name}, got {package_name}"
    )

  if not isinstance(data.get("is_published"), bool):
    errors.append("is_published must be true or false")

  data_safety = data.get("data_safety")
  if not isinstance(data_safety, dict):
    errors.append("data_safety must be an object")
  else:
    for section in ("data_collected", "data_shared"):
      categories = data_safety.get(section)
      if not isinstance(categories, list):
        errors.append(f"data_safety.{section} must be an array")
        continue
      _validate_categories(categories, f"data_safety.{section}", errors)

  if errors:
    raise ValueError("Invalid Play Store input:\n- " + "\n- ".join(errors))
  return data


def _validate_categories(categories, path, errors):
  for category_index, category in enumerate(categories):
    category_path = f"{path}[{category_index}]"
    if not isinstance(category, dict):
      errors.append(f"{category_path} must be an object")
      continue
    if not isinstance(category.get("category"), str):
      errors.append(f"{category_path}.category must be a string")
    types = category.get("types")
    if not isinstance(types, list):
      errors.append(f"{category_path}.types must be an array")
      continue
    for type_index, type_info in enumerate(types):
      type_path = f"{category_path}.types[{type_index}]"
      if not isinstance(type_info, dict):
        errors.append(f"{type_path} must be an object")
        continue
      if not isinstance(type_info.get("type"), str):
        errors.append(f"{type_path}.type must be a string")
      purposes = type_info.get("purposes")
      if not isinstance(purposes, list) or not all(
          isinstance(purpose, str) for purpose in purposes
      ):
        errors.append(f"{type_path}.purposes must be an array of strings")
      optional = type_info.get("optional")
      if optional is not None and not isinstance(optional, bool):
        errors.append(f"{type_path}.optional must be a boolean")
