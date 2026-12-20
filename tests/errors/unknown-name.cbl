      *> expect: unknown data name NOPE
       IDENTIFICATION DIVISION.
       PROGRAM-ID. E.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A BINARY-LONG.
       PROCEDURE DIVISION.
           MOVE 1 TO NOPE
           STOP RUN.
