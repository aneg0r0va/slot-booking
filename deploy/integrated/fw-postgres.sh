. /fw/rules/compose-postgres.sh
allow_in tcp 10.1.3.7 5432 "integrated Kubernetes node -> postgres:5432"
