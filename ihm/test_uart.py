import serial

with serial.Serial('/dev/ttyACM0', 115200, timeout=0.2) as port:
    while True:
        command = input("Commande : ")

        if command == "q":
            port.write(b"STOP\n")
            break

        port.reset_input_buffer()
        port.write((command + "\n").encode())

        for _ in range(10):
            line = port.readline().decode(errors="replace").strip()

            if line:
                print(line)

            if line.startswith(("ACK,", "ERR,")):
                break