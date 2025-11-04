PyChat Server

Developed by Daniel Gonzalez. This project demonstrates practical experience with network programming, concurrency, and scalable server design using core Python libraries

Overview
PyChat Server is a lightweight multi-threaded chat application built with Python sockets.
It allows multiple users to connect through a terminal using Telnet or any TCP client, create and join chat rooms, send messages, and manage user privacy with blocking and unblocking commands.
The system uses threading for concurrency and JSON files for persistent user data.

Features
User registration and login with persistent accounts
Private (tell), broadcast (shout), and room-based (say) messaging
Room creation, joining, and closing
Blocking and unblocking other users
Thread-safe access to shared data using locks
Graceful handling of bad input and disconnections

Technologies
Python 3
Standard libraries: socket, threading, json, os
Tested on Linux and Windows

How To Run
Start the server: python3 server.py 55555
Connect using Telnet:
telnet localhost 55555

Example Commands
register <user> <pass>     Create a new account
login <user> <pass>        Log in to an existing account
rooms                      List all active rooms
start <topic>              Create a new chat room
say <room#> <msg>          Send message to a room
tell <user> <msg>          Send a private message
block <user>               Block another user
quit                       Disconnect from the server

