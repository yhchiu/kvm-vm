#!/usr/bin/env python3
"""Interrupt one real kvm-vm-ip set on a disposable phase 9.4 guest."""

import argparse
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import signal
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('boundary', choices=['before-dispatch', 'after-dispatch', 'after-apply',
                                             'after-eject', 'after-insert', 'after-policy',
                                             'before-cleanup'])
    parser.add_argument('signal', choices=['SIGINT', 'SIGTERM', 'SIGKILL'])
    parser.add_argument('name')
    parser.add_argument('set_options', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.name.startswith('p94-'):
        parser.error('use a dedicated p94- test domain')
    # A noninteractive shell can start background jobs with SIGINT ignored.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    source = Path(__file__).resolve().parents[2] / 'tools/kvm-vm-ip'
    loader = importlib.machinery.SourceFileLoader('lab_ip', str(source))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    ip = importlib.util.module_from_spec(spec)
    loader.exec_module(ip)

    injected = False
    def interrupt(boundary):
        nonlocal injected
        if boundary == args.boundary and not injected:
            injected = True
            print('Injection:', boundary, args.signal, 'host pid', os.getpid(), flush=True)
            os.kill(os.getpid(), getattr(signal, args.signal))

    agent_call = ip.core.maintenance_agent_call
    def dispatch(name, request, deadline):
        argv = request.get('arguments', {}).get('arg', [])
        mutation = request['execute'] == 'guest-exec' and 'flock' in argv
        if mutation:
            interrupt('before-dispatch')
        result = agent_call(name, request, deadline)
        if mutation:
            print('Guest PID:', result.get('pid'), flush=True)
            interrupt('after-dispatch')
        return result

    save_phase = ip.journal_phase
    def phase(name, record, value):
        save_phase(name, record, value)
        if value == 'GUEST_APPLIED':
            interrupt('after-apply')
        if value == 'POLICY_SAVED':
            interrupt('after-policy')
        if value == 'COMPLETED':
            interrupt('before-cleanup')

    change_media = ip.media
    def media(name, target, *options):
        change_media(name, target, *options)
        interrupt('after-' + options[0].removeprefix('--'))

    ip.core.maintenance_agent_call = dispatch
    ip.journal_phase = phase
    ip.media = media
    return ip.change(ip.parser().parse_args(['set', args.name, *args.set_options]))


if __name__ == '__main__':
    sys.exit(main())
