"""
CabangKiosk - Hardware Interfacing Layer
Paket abstraksi kontrol perangkat keras (timbangan IoT, thermal printer, payment gateway)
dengan dukungan penuh Virtual Mock Mode. Bebas dari dependensi GUI.
"""

from hardware.scale_reader import (
    scale_reader,
    ScaleReader,
)
from hardware.printer import (
    printer_controller,
    ThermalPrinter,
)
from hardware.payment import (
    payment_gateway,
    PaymentGateway,
)

__all__ = [
    "scale_reader",
    "ScaleReader",
    "printer_controller",
    "ThermalPrinter",
    "payment_gateway",
    "PaymentGateway",
]
