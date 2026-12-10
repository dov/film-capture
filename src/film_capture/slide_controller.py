#!/usr/bin/env python3
######################################################################
#  An interface to the m5stack micropython control
#
#  2024-12-10 Tue
#######################################################################

import time, serial

class SlideController():
    def __init__(self,
                 port ='/dev/ttyUSB0'):
        self.ser = serial.Serial(port, 115200, timeout=0)
        self.ser.write(b'\x0c\r') # Send Ctrl-c to interrupt to clear state
        res = self.read_until_prompt()
    
    def read_until_prompt(self):
        '''Read everything up to the prompt character and return it'''
        res = b''
        while(1):
            ch = self.ser.read(1)
            if len(ch):
                res += ch
                if res.endswith(b'>>> '):
                    break
            else:
                time.sleep(0.01)
        return res[:-6].decode().replace('\r','')  # Get rid of prompt and \r

    def run_command(self, cmd):
      self.ser.write(cmd.encode() + b'\r')
      return self.read_until_prompt()
  
if __name__ == '__main__':
    sc = SlideController()
    sc.run_command('step_slide(-1)')
#    sc.run_command('step_slide(1)')
