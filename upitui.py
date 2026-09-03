from utils import *
from tui import TUI
from gui import GUI
from qr import scan_qr_codes
import sys

modem_connect = "connectmodem$_"
force_serial = "ser:"
class Runner:
    def __init__(self, disable_logging = False, UI=GUI):
        self.tui = UI(self.run_step, on_exit=self.exit_modem, read_qr=scan_qr_codes, title="UPI over Serial by Cryptane", extend_timeout=self.extend_timeout, decrease_timeout=self.decrease_timeout)
        self.logger = self.tui.log
        self.modem = None
        if disable_logging:
            self.tui.disable_logging()
        else:
            self.tui.enable_logging()

    def exit_modem(self):
        if self.modem:
            self.logger("Closing modem")
            self.modem.close()

    def extend_timeout(self):
        if self.modem:
            self.modem.set_timeout(30)

    def decrease_timeout(self):
        if self.modem:
            self.modem.set_timeout(10)

    def run_step(self, param):
        param = param.strip()
        if param=='init':
            self.logger("Discovering modems")
            modems = get_modems(self.logger)
            self.logger(str(modems))
            self.logger("Discovering carriers")
            carriers = get_all_carriers(modems, self.logger)
            resp_str = "Choose your modem"
            resp_dict = {}
            for modem in carriers:
                modem_name = f"{modem_connect}{modem}"
                modem_val = f"{modem}: {carriers[modem]}"
                resp_dict[modem_name] = modem_val
            return resp_str, resp_dict

        if param.startswith(modem_connect):
            self.exit_modem()
            param=param[len(modem_connect):]
            self.modem = Modem(param, self.logger)
            self.modem.open()
            self.logger("Initiating USSD")
            self.modem.init_ussd()
            self.logger("Initiating UPI")
            self.extend_timeout()
            resp= self.modem.init_upi()
            self.decrease_timeout()
            return resp

        if self.modem:
            if param.startswith(force_serial):
                param = param[len(force_serial):]
                self.modem.exec_cmd(param)
                return "", {}
            return self.modem.run_ussd(param)

    def start_program(self):
        self.extend_timeout()
        self.tui.run()

if __name__=='__main__':
    disable_logging = "--debug" not in sys.argv
    UI = TUI if "--tui" in sys.argv else GUI
    runner = Runner(disable_logging, UI)
    runner.start_program()

