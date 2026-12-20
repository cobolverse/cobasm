      * ADD, SUBTRACT, MULTIPLY, DIVIDE, COMPUTE and overflow
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ARITH.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 A               BINARY-LONG VALUE 10.
       01 B               BINARY-LONG VALUE 3.
       01 C               BINARY-LONG.
       01 D               BINARY-LONG.
       01 Q               BINARY-DOUBLE.
       01 R               BINARY-LONG.
       01 UC              BINARY-CHAR UNSIGNED VALUE 250.
       01 SC              BINARY-CHAR VALUE 120.
       01 T.
          05 TV           BINARY-LONG OCCURS 5.
       01 I               BINARY-LONG.
       PROCEDURE DIVISION.
           ADD A TO B
           DISPLAY A " " B
           ADD 1 2 3 TO A B
           DISPLAY A " " B
           SUBTRACT 4 FROM A
           SUBTRACT A B FROM C
           DISPLAY A " " B " " C
           ADD A B GIVING D
           DISPLAY D
           ADD A TO B GIVING D
           DISPLAY D
           SUBTRACT 1 FROM A GIVING D
           DISPLAY D
           MULTIPLY 3 BY A
           DISPLAY A
           MULTIPLY A BY B GIVING D
           DISPLAY D
           DIVIDE 4 INTO A
           DISPLAY A
           DIVIDE 7 INTO 50 GIVING D REMAINDER R
           DISPLAY D " " R
           DIVIDE -50 BY 7 GIVING D REMAINDER R
           DISPLAY D " " R
           COMPUTE C = A * 2 + B - (A - 1) * 3
           DISPLAY C
           COMPUTE C = -A
           DISPLAY C
           COMPUTE D = 100 / 7
           DISPLAY D
           COMPUTE Q = 2147483647 * 4
           DISPLAY Q
           MOVE 2147483647 TO C
           ADD 1 TO C
           DISPLAY C
           ADD 10 TO UC
           DISPLAY UC
           ADD 10 TO SC
           DISPLAY SC
           SUBTRACT 300 FROM UC
           DISPLAY UC
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > 5
               COMPUTE TV(I) = I * I
           END-PERFORM
           MOVE 0 TO C
           PERFORM VARYING I FROM 5 BY -1 UNTIL I < 1
               ADD TV(I) TO C
           END-PERFORM
           DISPLAY C " " TV(5) " " TV(I + 2)
           SET I TO 3
           SET I UP BY 2
           DISPLAY I
           SET I DOWN BY 4
           DISPLAY I
           STOP RUN.
