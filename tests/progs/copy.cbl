      $SET CONSTANT FLAVOR(2)
       >>DEFINE DEEP AS 3
       IDENTIFICATION DIVISION.
       PROGRAM-ID. COPIES.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       COPY "part.cpy" REPLACING ==:P:== BY ==CUST==.
       COPY "part.cpy" REPLACING ==:P:== BY ==ITEM==
                                 LEADING ==OLD== BY ==NEW==.
       PROCEDURE DIVISION.
           MOVE "ANN" TO CUST-NAME. MOVE "NUT" TO ITEM-NAME.
           MOVE 7 TO OLD-COUNT NEW-COUNT.
           DISPLAY CUST-NAME ITEM-NAME OLD-COUNT NEW-COUNT.
       >>IF DEEP > 2
           DISPLAY "DEEP".
       >>ELSE
           DISPLAY "WRONG".
       >>END-IF
       >>IF OTHER IS DEFINED
           THIS IS NOT COBOL
       >>END-IF
      $IF FLAVOR = 2
           DISPLAY "TWO".
      $ELSE
           DISPLAY "WRONG".
      $END
       REPLACE ==SAY== BY ==DISPLAY==.
           SAY "REPLACED".
       REPLACE OFF.
           STOP RUN.
