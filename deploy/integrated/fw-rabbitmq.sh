. /fw/rules/compose-rabbitmq.sh
allow_in tcp 10.1.3.7 5672 "integrated Kubernetes node -> rabbitmq:5672"
allow_in tcp 10.1.3.7 15692 "integrated Kubernetes node -> rabbitmq:15692"
