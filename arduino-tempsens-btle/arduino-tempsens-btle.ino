#include <DHT.h>

#define DHTPIN 2       // Data pin connected to Arduino Pin 4
#define DHTTYPE DHT11  // Sensor type

DHT dht(DHTPIN, DHTTYPE);

void setup() {
  Serial.begin(9600);
  dht.begin();
}

void loop() {
  delay(2000);  // DHT11 requires at least 1-2 seconds between reads
  float tempC = dht.readTemperature();

  if (isnan(tempC)) {
    Serial.println("ERR");
  } else {
    Serial.println(tempC, 2);  // Prints e.g. 24.50
  }
}
