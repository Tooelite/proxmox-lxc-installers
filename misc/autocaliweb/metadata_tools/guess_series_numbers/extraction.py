# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure title analysis that proposes series numbers for reviewed correction."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"

MAJORITY_RATIO = 0.6
MIN_SCHEMA_MATCHES = 2
