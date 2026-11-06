[out:json][timeout:180];
(
  node["power"="pole"]({bbox});
  node["power"="transformer"]({bbox});
  way["power"~"^(line|minor_line)$"]({bbox});
  way["natural"="coastline"]({bbox});
);
out geom;
