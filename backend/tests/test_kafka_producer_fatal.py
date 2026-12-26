import pytest
from confluent_kafka import KafkaError, KafkaException

from app.kafka import producer as kp


class _FatalProducer:
    def produce(self, *a, **k):
        pass

    def poll(self, *_):
        return 0

    def flush(self, *_):
        raise KafkaException(KafkaError(KafkaError._FATAL, "out of order sequence", fatal=True))


class _TransientProducer(_FatalProducer):
    def flush(self, *_):
        raise KafkaException(KafkaError(KafkaError._TRANSPORT, "broker down"))


def test_fatal_error_discards_shared_producer(monkeypatch):
    fake = _FatalProducer()
    monkeypatch.setattr(kp, "_producer", fake)
    with pytest.raises(KafkaException):
        kp.produce_batch([("t", "k", {"a": 1})])
    assert kp._producer is None


def test_non_fatal_error_keeps_producer(monkeypatch):
    fake = _TransientProducer()
    monkeypatch.setattr(kp, "_producer", fake)
    with pytest.raises(KafkaException):
        kp.produce_batch([("t", "k", {"a": 1})])
    assert kp._producer is fake
