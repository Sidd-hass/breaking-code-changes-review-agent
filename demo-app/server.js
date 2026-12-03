const express = require("express");
const { exec } = require("child_process");
const app = express();

app.get("/calc", (req, res) => {
  res.send(String(eval(req.query.expr)));
});

app.get("/ping", (req, res) => {
  exec("ping -c 1 " + req.query.host, (err, out) => res.send(out));
});

app.listen(3000);
