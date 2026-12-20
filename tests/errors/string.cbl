      *> expect: statement STRING is not supported
       IDENTIFICATION DIVISION.
       PROGRAM-ID. E.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A PIC X(4).
       PROCEDURE DIVISION.
           STRING "a" DELIMITED BY SIZE INTO A
           STOP RUN.
