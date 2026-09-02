import serial 
import serial.tools.list_ports
from time import sleep
import traceback

network_timeout=10
#This is the time within which the network replies to USSD commands

retry=3

def get_modems(logger=None):
    ports = serial.tools.list_ports.comports()
    modems = []
    for port in ports:
        port_name = port.device
        for i in range(retry):
            if logger:
                logger(f"Testing {port_name}")
            try:
                with serial.Serial(port=port_name, baudrate=9600, timeout=1, write_timeout=1) as ser:
                    resp = run_cmd(ser, "AT", logger=logger)
                    if "OK" in resp and port_name not in modems:
                        modems.append(port_name)
                        break
            except Exception as e:
                if logger:
                    logger(f"Exception: {str(e)}")

    return modems

def run_cmd(port, command, timeout=1, logger=None, threshold =0, current_retry = 0):
    if current_retry>retry:
        return ""
    if not command.endswith("\r\n"):
        command=command+"\r\n"
    try:
        port.write(command.encode())
    except serial.serialutil.SerialException as e:
        return ""
    quanta = 1
    response = ""
    for _ in range(timeout//quanta):
        sleep(quanta)
        if port.in_waiting > threshold:
            response += port.read(port.in_waiting).decode(errors="ignore").strip()
            if threshold !=0:
                if response.startswith(command.strip()):
                    response_temp = response[len(command.strip()):].strip()
                      
                if response_temp.count('"') >=2:
                    break
            else:
                break
    
    response += port.read(port.in_waiting).decode(errors="ignore").strip()
    if response.startswith(command.strip()):
        response = response[len(command.strip()):].strip()
    if logger:
        logger(f">>> {command}")
        logger(f"<<< {response}")
        if "error" in response.lower() and not (response.count('"')>=2 and "error" in extract_quotes(response).lower()):
            return run_cmd(port, command, timeout, logger, threshold, current_retry=current_retry+1)
    return response
    
def extract_quotes(text):
    if text.count('"')<2:
        return text
    return text[text.index('"')+1:text.rindex('"')]

def get_carrier(modem, logger=None, current_retry = 0):
    if current_retry > retry:
        return ""
    err=False
    with serial.Serial(port=modem, baudrate=9600, timeout=1, write_timeout=1) as ser:
        text = run_cmd(ser, "AT+COPS?", logger=logger)
        if "error" in text.lower():
            err=True
        if not err:
            carrier = extract_quotes(text)
            return carrier
    if err:
        return get_carrier(modem, logger, current_retry=current_retry+1)
    return ""

def get_all_carriers(modems, logger = None):
    carriers={}
    for modem in modems:
        carriers[modem]=get_carrier(modem, logger)
    return carriers

def split_to_menu(resp, logger=None):
    lines = resp.splitlines()
    resp_str=""
    resp_dict={}
    for line in lines:
        line = line.strip()
        if line.lower().startswith("or "):
            line=line[2:].strip()
        is_menu=False
        if '.' in line:
            key = line[:line.index(".")].strip()
            val = line[line.index(".")+1:].strip()
            if key.isdigit():
                resp_dict[key]=val
                is_menu=True
        if not is_menu:
            if not line:
                continue
            if logger:
                logger(f"[*] {line}")
            resp_str = f"{resp_str}\n{line}"

    return resp_str, resp_dict

class Modem:
    def __init__(self,modem, logger=None):
        self.modem = modem
        self.logger=logger

    def open(self):
        self.port = serial.Serial(port=self.modem, baudrate=9600, timeout=1, write_timeout=1)

    def close(self):
        try:
            self.port.close()
        except:
            pass

    def exec_cmd(self, cmd, timeout=1, threshold=0):
        return run_cmd(self.port, cmd, timeout, self.logger, threshold=threshold)

    def init_ussd(self):
        self.exec_cmd("AT+CUSD=2")
        self.exec_cmd("AT+CUSD=1")
        
    def set_timeout(self, timeout):
        global network_timeout
        network_timeout = timeout

    def run_ussd(self, ussd):
        resp= self.exec_cmd(f"AT+CUSD=1,\"{ussd}\",15", timeout=network_timeout, threshold=30)
        resp = extract_quotes(resp)
        return split_to_menu(resp, self.logger)

    def init_upi(self):
        resp= self.run_ussd("*99#")
        return resp