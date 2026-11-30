#include <DHT.h>
#include <SoftwareSerial.h>

// Pin definitions
#define DHTPIN 2          // DHT11 data pin
#define DHTTYPE DHT11     // Sensor type (change to DHT22 if using a DHT22)
#define BT_RX 4           // Arduino RX (connects to HC-05 TX)
#define BT_TX 5           // Arduino TX (connects to HC-05 RX)

DHT dht(DHTPIN, DHTTYPE);
SoftwareSerial btSerial(BT_RX, BT_TX);

void setup() {
  Serial.begin(9600);     // USB Serial for debugging / USB fallback
  btSerial.begin(9600);   // Default HC-05 data mode baud rate
  dht.begin();
}

void loop() {
  // DHT11 requires at least 2 seconds between readings
  delay(2000);

  float tempC = dht.readTemperature();

  // Skip transmitting if the sensor fails to return a valid number
  if (isnan(tempC)) {
    Serial.println("ERROR: Failed to read from DHT11");
    return;
  }

  // Send a single float per line for easy parsing in Python
  btSerial.println(tempC, 2);
  Serial.println(tempC, 2);
}
