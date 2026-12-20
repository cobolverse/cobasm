      *> expect: needs 1 subscript
       IDENTIFICATION DIVISION.
       PROGRAM-ID. E.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 T.
          05 V BINARY-LONG OCCURS 3.
       PROCEDURE DIVISION.
           MOVE 1 TO V
           STOP RUN.
