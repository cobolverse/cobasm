       IDENTIFICATION DIVISION.
       PROGRAM-ID. EDITING.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 N PIC S9(5)V99 VALUE -1234.5. 01 P PIC 9(7) VALUE 1234567.
       01 E1 PIC ZZ,ZZ9.99-. 01 E2 PIC $$,$$9.99CR.
       01 E3 PIC ***,**9.99.
       01 E4 PIC -(6)9.9. 01 E5 PIC 99/99/99. 01 E6 PIC Z(7).
       01 E7 PIC +Z(4)9.99. 01 E8 PIC XXBXX0XX. 01 E9 PIC 9(5).99DB.
       PROCEDURE DIVISION.
           MOVE N TO E1 E2 E3 E4 E7 E9.
           DISPLAY E1 "|" E2 "|" E3 "|" E4 "|" E7 "|" E9 "|".
           MOVE 7.5 TO E1 E2 E3 E4 E7 E9.
           DISPLAY E1 "|" E2 "|" E3 "|" E4 "|" E7 "|" E9 "|".
           MOVE 0 TO E1 E2 E3 E4 E6 E7.
           DISPLAY E1 "|" E2 "|" E3 "|" E4 "|" E6 "|" E7 "|".
           MOVE 291226 TO E5. MOVE "ABCDEF" TO E8. DISPLAY E5 " " E8.
           MOVE P TO E6. DISPLAY E6. MOVE -42.75 TO E1. MOVE E1 TO N.
           DISPLAY N.
           STOP RUN.
