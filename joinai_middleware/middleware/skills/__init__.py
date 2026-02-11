"""Skills module for deep-agents middleware.

This module provides a middleware system for loading and managing agent skills
using Anthropic's agent skills pattern with progressive disclosure.

Public API:
- SkillsMiddleware: Middleware for integrating skills into agent execution
- list_skills: List and merge skills from multiple directories (sync)
- list_skills_async: List and merge skills from multiple directories (async)
- SkillMetadata: Type definition for skill metadata

Example usage:
    >>> from pathlib import Path
    >>> from middleware.skills import SkillsMiddleware
    >>> 
    >>> middleware = SkillsMiddleware(
    ...     skills_dir="/path/to/primary/skills",
    ...     project_skills_dir="/path/to/project/skills",
    ... )
"""

from middleware.skills.skills_parallelism import SkillsMiddleware, SkillMetadata
from middleware.skills.skills_middleware import SkillsMiddleware as LegacySkillsMiddleware

__all__ = [
    "SkillsMiddleware",
    "LegacySkillsMiddleware",
    "SkillMetadata",
]
