      *> expect: GO TO is not supported
       IDENTIFICATION DIVISION.
       PROGRAM-ID. E.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A BINARY-LONG.
       PROCEDURE DIVISION.
       P1.
           GO TO P1.
           STOP RUN.
