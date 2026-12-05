FROM scratch
ENV PATH="/usr/local/bin:/usr/bin:/bin" LANG="C.UTF-8" HOME="/work"
COPY rootfs/ /
COPY --chmod=0444 coding_reference.py /usr/local/lib/evolution-lab/coding_reference.py
COPY --chmod=0555 entrypoint.py /usr/local/bin/evolution-lab-fixture
WORKDIR /work
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/evolution-lab-fixture"]
CMD ["fixture-v1"]
