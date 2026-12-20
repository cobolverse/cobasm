      *> expect: cobasm has no C library
       IDENTIFICATION DIVISION.
       PROGRAM-ID. E.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A BINARY-LONG.
       PROCEDURE DIVISION.
           CALL "printf" USING A
           STOP RUN.
