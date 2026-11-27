-- VentureBeat answers every request from the server with 429 Too Many Requests.
UPDATE sources SET enabled = false WHERE name = 'VentureBeat AI';
