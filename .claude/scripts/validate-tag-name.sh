#!/bin/bash
# Validates that git tags follow the naming convention (no 'v' prefix)
# Usage: validate-tag-name.sh <tag-name>

TAG_NAME="${1:-}"

if [ -z "$TAG_NAME" ]; then
  echo "Error: tag name required"
  exit 1
fi

# Check if tag starts with 'v' or 'V'
if [[ "$TAG_NAME" =~ ^[vV] ]]; then
  echo "❌ Tag naming convention violation: '$TAG_NAME'"
  echo ""
  echo "Tags must not start with 'v' or 'V' prefix."
  echo "Examples:"
  echo "  ✓ 0.1.0"
  echo "  ✓ 1.2.3"
  echo "  ✗ v0.1.0 (invalid)"
  echo "  ✗ V1.2.3 (invalid)"
  exit 1
fi

# Check if tag matches semantic versioning pattern
if ! [[ "$TAG_NAME" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9]+)?(\+[a-zA-Z0-9]+)?$ ]]; then
  echo "⚠️  Warning: tag '$TAG_NAME' doesn't match semantic versioning (MAJOR.MINOR.PATCH)"
fi

exit 0
