# HTTP/HTTPS egress proxy for agent containers: refuses every address that
# is not globally routable (host, home network, loopback, link-local).
FROM python:3.13-slim-trixie
COPY proxy.py /opt/proxy.py
USER 65534:65534
EXPOSE 3128
CMD ["python", "-u", "/opt/proxy.py"]
