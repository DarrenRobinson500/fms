"""Structured logs for the long-running services (build spec section 9): every line from fleetcore and
vdabridge names the robot and the mission, as key=value pairs after the message, so one robot's or one
mission's story can be found with grep:

    went offline robot=acme/R1 mission=- silent_for_s=2.6
"""
import logging


def _value(v):
    text = '-' if v is None or v == '' else str(v)
    return f'"{text}"' if ' ' in text else text


def log(logger, level, message, /, *, robot=None, mission=None, **fields):
    parts = [message, f'robot={_value(robot)}', f'mission={_value(mission)}']
    parts += [f'{k}={_value(v)}' for k, v in fields.items()]
    logger.log(level, ' '.join(parts))


def get(name):
    return logging.getLogger(name)
