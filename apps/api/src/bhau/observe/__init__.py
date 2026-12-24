"""Observability: what each model call cost, and what each scan did.

``RecordingProvider`` records every model call as a ``model_calls`` row, an
OpenTelemetry span and a log line. ``scan_context`` attributes work to a user
and scan. ``configure_tracing`` and ``configure_logging`` set up export at
boot. ``usage`` summarises the recorded calls for the dashboard.
"""
