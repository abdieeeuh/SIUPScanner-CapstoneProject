"""Run independently: python -m modules.form_worker. Never logs archive metadata."""
import logging
import time
from modules.form_dispatch import FormDispatch


def main():
    worker=FormDispatch()
    while True:
        try:
            if not worker.run_once():time.sleep(1)
        except KeyboardInterrupt:return
        except Exception as exc:
            logging.getLogger('arsip_vision.form_worker').warning('Pengiriman ditunda (%s)',type(exc).__name__)
            time.sleep(2)


if __name__=='__main__':main()
