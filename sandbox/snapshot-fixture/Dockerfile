FROM scratch
ENV PATH="/usr/local/bin:/usr/bin:/bin" LANG="C.UTF-8" HOME="/work"
COPY --chmod=0555 evolution-lab-fixture /usr/local/bin/evolution-lab-fixture
WORKDIR /work
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/evolution-lab-fixture"]
CMD ["fixture-v1"]
