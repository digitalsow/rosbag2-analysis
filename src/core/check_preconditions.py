"""Strict loading and evaluation of the editable legacy preconditions file."""
from pathlib import Path

from src.core.configuration import ConfigError, read_yaml
from src.core.workflow_contract import ACQUISITIONS, JOBS, PLOT_DEPENDENCIES, enabled


def load_preconditions(preconditions_dir):
    root = read_yaml(Path(preconditions_dir) / "preconditions.yaml")
    if set(root) != {"plots", "jobs"}:
        raise ConfigError("Preconditions must contain plots and jobs mappings")
    result = {}
    known = {"plots": PLOT_DEPENDENCIES, "jobs": JOBS, "aquisition": ACQUISITIONS}
    for section in ("plots", "jobs"):
        rules = root[section]
        if not isinstance(rules, dict):
            raise ConfigError(f"Preconditions.{section} must be a mapping")
        rules = rules.get("_preconditions", rules)
        if not isinstance(rules, dict):
            raise ConfigError(f"Preconditions.{section}._preconditions must be a mapping")
        for name, block in rules.items():
            if name not in known[section]:
                raise ConfigError(f"Unknown precondition operation: {section}.{name}")
            if not isinstance(block, dict) or set(block) not in ({"all"}, {"any"}):
                raise ConfigError(f"Precondition {section}.{name} must contain exactly all or any")
            conditions = next(iter(block.values()))
            if not isinstance(conditions, list) or not conditions:
                raise ConfigError(f"Precondition {section}.{name} must contain non-empty rules")
            for rule in conditions:
                if (not isinstance(rule, dict) or set(rule) != {"type", "key"}
                        or not isinstance(rule["type"], str) or not isinstance(rule["key"], str)
                        or rule["type"] not in known or rule["key"] not in known[rule["type"]]):
                    raise ConfigError(f"Invalid rule for precondition {section}.{name}")
        result[section] = rules
    return result


def _eval_rule(rule, cfg):
    return enabled(cfg.get(rule["type"], {}).get(rule["key"], False))


def _eval_block(block, cfg):
    matches = [_eval_rule(rule, cfg) for rule in next(iter(block.values()))]
    ok = all(matches) if "all" in block else any(matches)
    return ok, [] if ok else ["Required configured operations are not enabled"]


def check_preconditions(cfg, logger, preconditions_dir):
    """Compatibility boolean interface; missing/invalid rules are explicit failures."""
    try:
        rules = load_preconditions(preconditions_dir)
        for section, blocks in rules.items():
            for name, block in blocks.items():
                if enabled(cfg.get(section, {}).get(name, False)) and not _eval_block(block, cfg)[0]:
                    logger.error("Preconditions not met for %s.%s", section, name)
                    return False
    except ConfigError as error:
        logger.error("%s", error)
        return False
    return True
