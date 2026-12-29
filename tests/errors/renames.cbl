      *> expect: level 66 (RENAMES) is not supported
       IDENTIFICATION DIVISION.
       PROGRAM-ID. E.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 G. 05 A PIC X. 05 B PIC X.
          66 AB RENAMES A THRU B.
       PROCEDURE DIVISION.
           DISPLAY AB. STOP RUN.
