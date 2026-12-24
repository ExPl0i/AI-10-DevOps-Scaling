// Forgejo сообщает действиям свой адрес для браузера: http://localhost:3000. Внутри контейнера задания localhost –
// это сам контейнер, поэтому соединения действий Node.js с localhost:3000 направляются в контейнер forgejo.
const net = require("net");
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const options = Array.isArray(args[0]) ? args[0][0] : args[0];
  if (options && typeof options === "object" && options.host === "localhost" && Number(options.port) === 3000) {
    options.host = "forgejo";
  }
  return connect.apply(this, args);
};
