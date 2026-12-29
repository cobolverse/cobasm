       IDENTIFICATION DIVISION.
       PROGRAM-ID. TABSORT.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 T. 05 E OCCURS 200. 10 K PIC S9(4) COMP-3. 10 N PIC 9(3).
       01 X PIC 9(6) VALUE 17. 01 I PIC 9(3). 01 BAD PIC 9(3) VALUE 0.
       PROCEDURE DIVISION.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 200
              COMPUTE X = FUNCTION MOD(X * 57 + 11, 997)
              COMPUTE K(I) = FUNCTION MOD(X, 40) - 20 MOVE I TO N(I)
           END-PERFORM.
           SORT E DESCENDING KEY K.
           PERFORM VARYING I FROM 2 BY 1 UNTIL I > 200
              IF K(I) > K(I - 1) OR K(I) = K(I - 1) AND N(I) < N(I - 1)
                 ADD 1 TO BAD END-IF
           END-PERFORM.
           DISPLAY BAD " " K(1) " " N(1) " " K(200) " " N(200).
           STOP RUN.
