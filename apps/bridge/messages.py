"""Turning MQTT messages into checked VDA 5050 messages and back.

    decode(topic, payload) -> Inbound message, or raises InvalidMessage saying why
    encode(kind, manufacturer, serial, body) -> (topic, payload bytes) for an outbound message

Topics are <interface>/<major version>/<manufacturer>/<serialNumber>/<topic> (VDA 5050 2.x). A message is
refused if its topic is not one the FMS reads, if it is not JSON, if it fails its schema, or if the
manufacturer or serial number inside it is not the one in its topic (one robot must not speak for another).
"""
import json
from dataclasses import dataclass

from django.conf import settings
from pydantic import ValidationError

from .vda5050 import CUSTOM_INBOUND, INBOUND, OUTBOUND

READ = {**INBOUND, **CUSTOM_INBOUND}   # every topic the FMS reads

MAX_PAYLOAD_BYTES = 256 * 1024


class InvalidMessage(ValueError):
    """Why a message was refused. manufacturer and serial are what the topic said, when it said anything."""

    def __init__(self, reason, *, topic='', manufacturer=None, serial=None):
        super().__init__(reason)
        self.reason, self.topic, self.manufacturer, self.serial = reason, topic, manufacturer, serial


@dataclass(frozen=True)
class Topic:
    interface: str
    version: str
    manufacturer: str
    serial: str
    kind: str

    def __str__(self):
        return f'{self.interface}/{self.version}/{self.manufacturer}/{self.serial}/{self.kind}'


def topic_for(manufacturer, serial, kind):
    return Topic(settings.VDA_INTERFACE, settings.VDA_MAJOR_VERSION, manufacturer, serial, kind)


def subscriptions():
    """The topics the bridge subscribes to: every robot's inbound topics."""
    return [str(topic_for('+', '+', kind)) for kind in READ]


def parse_topic(topic):
    parts = topic.split('/')
    if len(parts) != 5 or not all(parts):
        raise InvalidMessage(f'Topic {topic} is not <interface>/<version>/<manufacturer>/<serial>/<topic>.', topic=topic)
    t = Topic(*parts)
    if t.interface != settings.VDA_INTERFACE or t.version != settings.VDA_MAJOR_VERSION:
        raise InvalidMessage(f'Topic {topic} is not {settings.VDA_INTERFACE}/{settings.VDA_MAJOR_VERSION}.',
                             topic=topic, manufacturer=t.manufacturer, serial=t.serial)
    if t.kind not in READ:
        raise InvalidMessage(f'{t.kind} is not a topic the FMS reads.', topic=topic,
                             manufacturer=t.manufacturer, serial=t.serial)
    return t


def _describe(exc: ValidationError):
    """A short reading of pydantic's errors: 'batteryState: Field required; ...'."""
    parts = []
    for err in exc.errors()[:5]:
        where = '.'.join(str(p) for p in err['loc']) or 'message'
        parts.append(f'{where}: {err["msg"]}')
    more = len(exc.errors()) - 5
    return '; '.join(parts) + (f' (and {more} more)' if more > 0 else '')


def decode(topic, payload):
    """The checked message for an MQTT topic and payload (bytes or str), or InvalidMessage."""
    t = parse_topic(topic)
    ids = {'topic': topic, 'manufacturer': t.manufacturer, 'serial': t.serial}
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise InvalidMessage(f'The message is {len(payload)} bytes; at most {MAX_PAYLOAD_BYTES} are read.', **ids)
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        raise InvalidMessage('The message is not JSON.', **ids)
    if not isinstance(data, dict):
        raise InvalidMessage('The message must be a JSON object.', **ids)
    try:
        message = READ[t.kind].model_validate(data)
    except ValidationError as exc:
        raise InvalidMessage(f'{t.kind} does not match VDA 5050: {_describe(exc)}', **ids)
    if message.manufacturer != t.manufacturer or message.serialNumber != t.serial:
        raise InvalidMessage(f'The message says it is from {message.manufacturer}/{message.serialNumber} '
                             f'but came on {t.manufacturer}/{t.serial}.', **ids)
    return t, message


def encode(kind, manufacturer, serial, body):
    """Checks an outbound message against its schema and returns (topic, payload bytes). Raises
    pydantic's ValidationError: the FMS must never send a robot something malformed."""
    message = OUTBOUND[kind].model_validate({**body, 'manufacturer': manufacturer, 'serialNumber': serial})
    return str(topic_for(manufacturer, serial, kind)), message.model_dump_json(exclude_none=True).encode()
