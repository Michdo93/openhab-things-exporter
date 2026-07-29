# openHAB Things Exporter

Exports openHAB Things to `.things` files.

## Requirements

You have to install following via pip:

```
pip install python-openhab-rest-client
```

## Usage

You can run this application like this:

```
python export_things.py --url http://192.168.1.10:8080 --token oh.xxx...
python export_things.py --url http://192.168.1.10:8080 --user admin --password secret
python export_things.py --url http://192.168.1.10:8080 --token oh.xxx... --out ./things
```
